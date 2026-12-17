#!/usr/bin/env python3
"""Place LUT drivers beside receivers for unverified intra-tile input muxes."""

import argparse
import csv
import json
from pathlib import Path
import re

from prjxray.db import Database

from lut_bank import PART
from slicem_wide_ram import json_text, write_files
import xc7target


def pending_features(ledger):
    with ledger.open() as source:
        return [row["feature"] for row in csv.DictReader(source, delimiter="\t")
                if row["upstream_mapping"] == "named" and row["controlled_tiles"] == row["replayed_tiles"] == "0"
                and ".IMUX" in row["feature"]]


def tile_connections(root, kind):
    topology = json.loads((root / f"tile_type_{kind}.json").read_text())
    pins = {item["wire"]: (site["x_coord"], pin) for site in topology["sites"]
            for pin, item in site["site_pins"].items() if item["wire"]}
    routing = (root / f"ppips_{kind.lower()}.db").read_text().splitlines()
    fixed = dict(line.split()[0].split(".")[1:] for line in routing if line.endswith(" always"))
    return pins, fixed


def select_sites(root, grid, features, output, scope, limit, excluded):
    choices = []
    output_indices = range(8, 16) if output == "O6" else range(16, 24)
    driver_bel = "5FF" if output == "5Q" else f"{output[1]}LUT"
    for side in ("L", "R"):
        kind = f"CLBLL_{side}"
        tiles = sorted(tile for tile in grid.tiles() if tile.startswith(f"{kind}_") and tile not in excluded)
        geometry = {tile: grid.loc_of_tilename(tile) for tile in tiles}
        pins, fixed = tile_connections(root, kind)
        inputs = {wire: name for name, wire in fixed.items() if name in pins and wire.startswith("CLBLL_IMUX")}
        anchors = []

        def separation(tile):
            where = geometry[tile]
            return min((abs(x - where.grid_x) + abs(y - where.grid_y) for x, y in anchors), default=10000)

        for feature in features:
            orientation, mux, wire = feature.split(".")
            source = re.fullmatch(r"LOGIC_OUTS(?:_L)?(\d+)", wire)
            destination = re.fullmatch(r"IMUX(?:_L)?(\d+)", mux)
            if orientation != f"INT_{side}" or source is None or destination is None:
                continue
            output_index = int(source[1])
            if output_index not in output_indices:
                continue
            source_site, source_pin = pins[fixed[f"CLBLL_LOGIC_OUTS{output_index}"]]
            sink_site, sink_pin = pins[inputs[f"CLBLL_IMUX{destination[1]}"]]
            same_slice = source_site == sink_site
            same_lut = same_slice and source_pin[0] == sink_pin[0] and output != "5Q"
            placement = "self" if same_lut else "slice" if same_slice else "tile"
            if scope != placement:
                continue
            if not tiles:
                raise ValueError(f"Insufficient unused {kind} tiles for {feature}")
            tile = max(tiles, key=separation)
            tiles.remove(tile)
            where = geometry[tile]
            anchors.append((where.grid_x, where.grid_y))
            sites = sorted(grid.gridinfo_at_tilename(tile).sites,
                           key=lambda site: int(site.split("_X")[1].split("Y")[0]))
            index = len(choices)
            choices.append({
                "source": f"driver_{index:03d}", "source_site": sites[source_site],
                "source_bel": f"{source_pin[0]}{driver_bel}",
                "sink": f"driver_{index:03d}" if same_lut else f"sink_{index:03d}",
                "sink_site": sites[sink_site], "sink_bel": f"{sink_pin[0]}6LUT",
                "sink_bel_pin": f"A{sink_pin[1]}", "tile": tile, "mux": mux, "wire": wire, "feature": feature,
            })
            if len(anchors) == limit:
                break
    return choices


def verilog(choices, output, *, occupy_mux_output=False):
    lines = [
        "module imux_local_probe(input wire clk, switch0, switch1, output wire led);",
        f"    wire [{len(choices) - 1}:0] drivers, outputs;",
        "    reg state = 1'b0; always @(posedge clk) state <= state ^ switch0;",
    ]
    if occupy_mux_output:
        lines.extend((f"    wire [{len(choices) - 1}:0] occupied_mux;",
                      "    assign led = ^outputs ^ ^occupied_mux ^ state;"))
    else:
        lines.append("    assign led = ^outputs ^ state;")
    for index, row in enumerate(choices):
        if output == "5Q":
            driver = (f"    FDRE {row['source']} (.C(clk), .CE(1'b1), .R(1'b0), "
                      f".D(switch{index % 2}), .Q(drivers[{index}]));")
        else:
            init = (6, 9, 7, 11)[index % 4]
            driver = (f'    LUT2 #(.INIT(4\'h{init:x})) {row["source"]} '
                      f"(.I0(switch0),.I1(switch1),.O(drivers[{index}]));")
        lines.extend((
            f'    (* LOC = "{row["source_site"]}", BEL = "{row["source_bel"]}", DONT_TOUCH = "TRUE" *)',
            driver,
            f'    (* LOC = "{row["sink_site"]}", BEL = "{row["sink_bel"]}", DONT_TOUCH = "TRUE" *)',
            f'    LUT1 #(.INIT(2\'h1)) {row["sink"]} (.I0(drivers[{index}]),.O(outputs[{index}]));',
        ))
    if occupy_mux_output:
        for index, row in enumerate(choices):
            ff_bel = f"{row['source_bel'][0]}5FF"
            lines.extend((
                f'    (* LOC = "{row["source_site"]}", BEL = "{ff_bel}", DONT_TOUCH = "TRUE" *)',
                f"    FDRE occupy_{index} (.C(clk), .CE(1'b1), .R(1'b0), .D(switch{index % 2}), "
                f".Q(occupied_mux[{index}]));",
            ))
    return "\n".join([*lines, "endmodule", ""])


def feedback_verilog(choices):
    lines = [
        "module imux_local_probe(input wire clk, switch0, switch1, output wire led);",
        f"    wire [{len(choices) - 1}:0] drivers;",
        "    reg state = 1'b0; always @(posedge clk) state <= state ^ switch0;",
        "    assign led = state;",
    ]
    for index, row in enumerate(choices):
        lines.extend((
            f'    (* LOC = "{row["source_site"]}", BEL = "{row["source_bel"]}", DONT_TOUCH = "TRUE" *)',
            f'    LUT2 #(.INIT(4\'ha)) {row["source"]} '
            f"(.I0(switch{index % 2}),.I1(drivers[{index}]),.O(drivers[{index}]));",
        ))
    return "\n".join([*lines, "endmodule", ""])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--source-output", choices=("O5", "O6", "5Q"), required=True)
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--same-slice", action="store_const", const="slice", dest="scope",
                       help="Use different LUTs within one slice")
    scope.add_argument("--self-feedback", action="store_const", const="self", dest="scope",
                       help="Connect a LUT output to its own unused input")
    parser.set_defaults(scope="tile")
    parser.add_argument("--per-side", type=int, default=8)
    parser.add_argument("--exclude", type=Path, action="append", default=[],
                        help="Previous choices.json files whose tiles must remain unused")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if args.per_side < 1:
        parser.error("the number of targets per side must be positive")
    if args.scope == "self" and args.source_output != "O6":
        parser.error("self-feedback fixtures require --source-output O6")
    root = xc7target.database(args.openxc7)
    grid = Database(str(root), PART).grid()
    excluded = {row["tile"] for path in args.exclude for row in json.loads(path.read_text())}
    choices = select_sites(root, grid, pending_features(args.ledger), args.source_output, args.scope,
                           args.per_side, excluded)
    if not choices:
        parser.error("the ledger has no remaining choices for this driver output")
    columns = tuple(choices[0])
    write_files(args.output, {
        "probe.v": feedback_verilog(choices) if args.scope == "self" else verilog(choices, args.source_output),
        "choices.json": json_text(choices),
        "choices.tsv": "\t".join(columns) + "\n" + "".join(
            "\t".join(choice[field] for field in columns) + "\n" for choice in choices),
    })
    (args.output / "imux_bank.v").symlink_to("probe.v")
    (args.output / "placements.tsv").symlink_to("choices.tsv")
    print(f"Prepared {len(choices)} unverified intra-tile input mux choices driven by {args.source_output}")


if __name__ == "__main__":
    main()
