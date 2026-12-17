#!/usr/bin/env python3
"""Place point-to-point designs for unchecked CLB output switches."""

import argparse
from collections import Counter
import csv
from pathlib import Path
import re

from prjxray.db import Database

from imux_local import tile_connections, verilog
from lut_bank import PART
from slicem_wide_ram import write_files
import xc7target


LOGIC_OUTPUT = re.compile(r"LOGIC_OUTS(?:_L)?(\d+)")
WIRE_START = re.compile(r"([NESW][NESWLR])\d+BEG(?:\d+|_[NS]\d+)")
FAN_BYPASS = re.compile(r"(FAN|BYP)_ALT\d+")
DIRECTIONS = {
    "NE": (5, -5), "NW": (-5, -5), "SE": (5, 5), "SW": (-5, 5),
    "NN": (0, -5), "NL": (0, -5), "NR": (0, -5),
    "SS": (0, 5), "SL": (0, 5), "SR": (0, 5),
    "EE": (5, 0), "EL": (5, 0), "ER": (5, 0),
    "WW": (-5, 0), "WL": (-5, 0), "WR": (-5, 0),
}


def table(path):
    with path.open() as source:
        return list(csv.DictReader(source, delimiter="\t"))


def select_sites(root, grid, features, output, directions, limit, earlier, *, fan_bypass=False):
    choices = []
    pattern = FAN_BYPASS if fan_bypass else WIRE_START
    outputs = range(8, 16) if output == "O6" else range(16, 24)
    source_bel = "5FF" if output == "5Q" else f"{output[1]}LUT"
    excluded_tiles = {row["tile"] for row in earlier}
    excluded_sites = {row["sink_site"] for row in earlier}
    for side in ("L", "R"):
        kind = f"CLBLL_{side}"
        tiles = sorted(tile for tile in grid.tiles() if tile.startswith(f"{kind}_") and tile not in excluded_tiles
                       and not excluded_sites.intersection(grid.gridinfo_at_tilename(tile).sites))
        coords = {tile: grid.loc_of_tilename(tile) for tile in tiles}
        pins, fixed = tile_connections(root, kind)
        placed = []
        counts = Counter()
        for feature in features:
            tile_type, destination, source = feature.split(".")
            wire = LOGIC_OUTPUT.fullmatch(source)
            direction = pattern.fullmatch(destination)
            if tile_type != f"INT_{side}" or wire is None or direction is None or int(wire[1]) not in outputs:
                continue
            family = direction[1]
            if family not in directions or counts[family] == limit:
                continue
            if len(tiles) < 2:
                raise ValueError(f"Insufficient independent {kind} tiles for {feature}")
            source_slice, driver_pin = pins[fixed[f"CLBLL_LOGIC_OUTS{wire[1]}"]]

            def separation(tile):
                point = coords[tile]
                return min((abs(point.grid_x - old.grid_x) + abs(point.grid_y - old.grid_y)
                            for old in placed), default=1000)

            tile = max(tiles, key=separation)
            tiles.remove(tile)
            point = coords[tile]
            dx, dy = (5, 0) if fan_bypass else DIRECTIONS[family]
            x, y = point.grid_x + dx, point.grid_y + dy
            sink_tile = min(tiles, key=lambda t: abs(coords[t].grid_x - x) + abs(coords[t].grid_y - y))
            tiles.remove(sink_tile)
            placed.extend((point, coords[sink_tile]))
            source_sites = sorted(grid.gridinfo_at_tilename(tile).sites,
                                  key=lambda name: int(name.split("_X")[1].split("Y")[0]))
            index = len(choices)
            choices.append({
                "source": f"driver_{index:03d}", "source_site": source_sites[source_slice],
                "source_bel": f"{driver_pin[0]}{source_bel}", "sink": f"sink_{index:03d}",
                "sink_site": min(grid.gridinfo_at_tilename(sink_tile).sites), "sink_bel": "A6LUT",
                "sink_bel_pin": f"A{index % 6 + 1}", "tile": tile, "mux": destination, "wire": source,
                "feature": feature,
            })
            counts[family] += 1
    return choices


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--source-output", choices=("O5", "O6", "5Q"), required=True)
    parser.add_argument("--direction", choices=DIRECTIONS, action="append", default=[],
                        help="Select an additional or alternative wire family. The default is NE, NW, SE and SW.")
    parser.add_argument("--fan-bypass", action="store_true", help="Select FAN_ALT and BYP_ALT switches")
    parser.add_argument("--per-direction", type=int, default=2)
    parser.add_argument("--occupy-mux-output", action="store_true",
                        help="Use a second flip-flop to keep the side output free of the O6 test net")
    parser.add_argument("--exclude", type=Path, action="append", default=[],
                        help="Previous choices.tsv files whose switches and tile placements must stay unused")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if args.per_direction < 1:
        parser.error("the number of targets per direction must be positive")
    if args.occupy_mux_output and args.source_output != "O6":
        parser.error("occupying the side output requires an O6 driver")
    if args.fan_bypass and args.direction:
        parser.error("FAN_ALT and BYP_ALT have no direction filter")
    root = xc7target.database(args.openxc7)
    earlier = [row for path in args.exclude for row in table(path)]
    excluded = {row["feature"] for row in earlier}
    features = [row["feature"] for row in table(args.ledger) if row["upstream_mapping"] == "named"
                and row["controlled_tiles"] == row["replayed_tiles"] == "0" and row["feature"] not in excluded]
    directions = {"FAN", "BYP"} if args.fan_bypass else set(args.direction or ("NE", "NW", "SE", "SW"))
    choices = select_sites(root, Database(str(root), PART).grid(), features, args.source_output, directions,
                           args.per_direction, earlier, fan_bypass=args.fan_bypass)
    if not choices:
        parser.error("no unchecked switches remain for these wire families and source output")
    columns = tuple(choices[0])
    write_files(args.output, {
        "probe.v": verilog(choices, args.source_output, occupy_mux_output=args.occupy_mux_output),
        "choices.tsv": "\t".join(columns) + "\n" + "".join(
            "\t".join(choice[field] for field in columns) + "\n" for choice in choices),
    })
    (args.output / "imux_bank.v").symlink_to("probe.v")
    (args.output / "placements.tsv").symlink_to("choices.tsv")
    print(f"Prepared {len(choices)} named routing switches driven by {args.source_output}")


if __name__ == "__main__":
    main()
