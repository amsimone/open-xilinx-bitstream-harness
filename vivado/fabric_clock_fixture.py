#!/usr/bin/env python3
"""Place a Basys 3 fabric-clock selector fixture across two clock rows."""

import argparse
from pathlib import Path
from random import Random

from prjxray.db import Database

from lut_bank import PART
from slicem_wide_ram import write_files


CHOICES = (
    ("L", 4, 25, 0, "WR1END1"),
    ("L", 24, 37, 0, "FAN_BOUNCE5"),
    ("L", 4, 43, 1, "SR1END1"),
    ("L", 24, 58, 1, "FAN_BOUNCE5"),
    ("R", 19, 66, 0, "SR1END1"),
    ("R", 31, 77, 0, "FAN_BOUNCE5"),
    ("R", 19, 85, 1, "ER1END1"),
    ("R", 31, 97, 1, "SR1END1"),
    ("L", 24, 28, 1, "WR1END1"),
    ("R", 31, 47, 0, "ER1END1"),
    ("L", 4, 74, 0, "SR1END1"),
    ("R", 19, 91, 1, "FAN_BOUNCE5"),
)


def site_names(grid, tile):
    return sorted(grid.gridinfo_at_tilename(tile).sites, key=lambda name: int(name.split("_X")[1].split("Y")[0]))


def fixture(grid):
    tiles = set(grid.tiles())
    rng = Random(188)
    netlist = ["module fabric_clock_probe(input clk, switch0, switch1, output led);",
               f"    wire [{len(CHOICES)-1}:0] state;"]
    routes = ["net\tdriver\tsink\ttile\tmux\tsource"]
    placements = ["net\tdriver_site\tsink_site"]
    for index, (side, x, y, mux, source) in enumerate(CHOICES):
        net, driver, sink = f"clock{index}", f"launch{index}", f"capture{index}"
        sink_site = site_names(grid, f"CLBLL_{side}_X{x}Y{y}")[1-mux]
        east = source == "ER1END1" or (source != "WR1END1" and side == "R")
        distances = (2, 1, 3, 4) if east else (-2, -1, -3, -4)
        driver_tile = next(tile for distance in distances for orientation in ("L", "R") for kind in ("CLBLL", "CLBLM")
                           if (tile := f"{kind}_{orientation}_X{x+distance}Y{y}") in tiles)
        driver_site = site_names(grid, driver_tile)[index % 2]
        clock = f"CLK{'_L' if side == 'L' else ''}{mux}"
        routes.append("\t".join((net, driver, sink, f"INT_{side}_X{x}Y{y}", clock, source)))
        placements.append("\t".join((net, driver_site, sink_site)))
        init = rng.choice((1, 2, 4, 6, 7, 8, 9, 11, 13, 14))
        netlist.extend((
            f"    wire {net};",
            f'    (* LOC="{driver_site}", BEL="A6LUT", DONT_TOUCH="TRUE" *)',
            f"    LUT2 #(.INIT(4'h{init:x})) {driver} (.I0(switch0), .I1(switch1), .O({net}));",
            f'    (* LOC="{sink_site}", BEL="AFF", DONT_TOUCH="TRUE" *)',
            f"    FDRE {sink} (.C({net}), .CE(1'b1), .D(clk), .R(1'b0), .Q(state[{index}]));",
        ))
    netlist.extend(("    assign led=^state;", "endmodule"))
    return {"imux_bank.v": "\n".join(netlist) + "\n", "choices.tsv": "\n".join(routes) + "\n",
            "placements.tsv": "\n".join(placements) + "\n"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    grid = Database(str(args.openxc7 / "share/prjxray-db/artix7"), PART).grid()
    write_files(args.output, fixture(grid))


if __name__ == "__main__":
    main()
