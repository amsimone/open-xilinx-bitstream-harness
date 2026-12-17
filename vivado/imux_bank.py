#!/usr/bin/env python3
"""Generate spatially separated single-sink interconnect test nets."""

import argparse
from collections import defaultdict
import json
from pathlib import Path

from prjxray.db import Database

from lut_bank import PART, physical_sites
from slicem_wide_ram import json_text, write_files
import xc7target


def select_sites(db, inventory, count, excluded):
    grid = db.grid()
    groups = defaultdict(list)
    for site, tile, kind, row in physical_sites(db, inventory):
        if grid.gridinfo_at_tilename(tile).sites[site] != "SLICEL":
            continue
        loc = grid.loc_of_tilename(tile)
        side = kind[-1]
        groups[side, row].append((site, tile, loc.grid_x, loc.grid_y))
    choices = []
    occupied = set(excluded)
    anchors = []

    def separation(x, y):
        return min((abs(x - px) + abs(y - py) for px, py in anchors), default=1000)

    by_row = defaultdict(list)
    for (_, row), group in groups.items():
        by_row[row].extend(group)
    for (side, row), group in sorted(groups.items()):
        for _ in range(count):
            sink, tile, x, y = max((entry for entry in group if entry[0] not in occupied and entry[1] not in occupied),
                                   key=lambda entry: separation(entry[2], entry[3]))
            if separation(x, y) < 6:
                raise ValueError(f"Insufficient separated sink tiles for {side} row {row}")
            reachable = sorted((abs(sx - x) + abs(sy - y), name, st)
                               for name, st, sx, sy in by_row[row]
                               if name not in occupied and st not in occupied and 4 <= abs(sx - x) + abs(sy - y) <= 8)
            if not reachable:
                raise ValueError(f"No separate nearby source for {tile}")
            _, driver, driver_tile = reachable[0]
            index = len(choices)
            choices.append({
                "source": f"driver_{index:03d}", "source_site": driver,
                "sink": f"sink_{index:03d}", "sink_site": sink, "sink_tile": tile,
                "sink_bel_pin": f"A{1 + index % 6}", "orientation": side, "row": row,
            })
            occupied.update((sink, tile, driver, driver_tile))
            anchors.append((x, y))
    return choices


def verilog(choices):
    lines = [
        "module imux_bank(input wire clk, input wire switch0, input wire switch1, output wire led);",
        "    reg [7:0] state = 8'h87;",
        "    always @(posedge clk) state <= {state[6:0], state[7] ^ state[5] ^ switch0};",
        f"    wire [{len(choices) - 1}:0] probes;",
        f"    wire [{len(choices) - 1}:0] sinks;",
        "    assign led = ^sinks ^ switch1;",
    ]
    for index, row in enumerate(choices):
        lines += [
            f'    (* LOC = "{row["source_site"]}", BEL = "AFF", DONT_TOUCH = "TRUE" *)',
            f'    FDRE {row["source"]} (.C(clk), .CE(1\'b1), .R(1\'b0),'
            f" .D(state[{index % 8}]), .Q(probes[{index}]));",
            f'    (* LOC = "{row["sink_site"]}", BEL = "A6LUT", DONT_TOUCH = "TRUE" *)',
            f"    LUT1 #(.INIT(2'b01)) {row['sink']} (.I0(probes[{index}]), .O(sinks[{index}]));",
        ]
    return "\n".join([*lines, "endmodule", ""])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--per-group", type=int, default=8)
    parser.add_argument("--exclude", type=Path, action="append", default=[],
                        help="Previous placements.json files whose sink tiles must remain unused")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if args.per_group < 1:
        parser.error("the number of targets in each group must be positive")
    db = Database(str(xc7target.database(args.openxc7)), PART)
    excluded = {row["sink_tile"] for path in args.exclude for row in json.loads(path.read_text())}
    choices = select_sites(db, args.inventory, args.per_group, excluded)
    columns = tuple(choices[0])
    write_files(args.output, {
        "imux_bank.v": verilog(choices), "placements.json": json_text(choices),
        "placements.tsv": "\t".join(columns) + "\n" + "".join(
            "\t".join(str(choice[field]) for field in columns) + "\n" for choice in choices),
    })
    print(f"Prepared {len(choices)} single-sink inputs across three configuration rows and both tile orientations")


if __name__ == "__main__":
    main()
