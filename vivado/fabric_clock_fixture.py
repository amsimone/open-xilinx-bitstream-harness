#!/usr/bin/env python3
"""Place Basys 3 fixtures for fabric-driven clock and reset selectors."""

import argparse
from pathlib import Path
from random import Random

from prjxray.db import Database

from lut_bank import PART
from slicem_wide_ram import write_files
import xc7target


CLOCK_CHOICES = (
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
RESET_PILOT = (
    ("L", 4, 20, 0, "SW6END1"), ("L", 24, 32, 0, "WW4END2"), ("L", 4, 45, 1, "GFAN1"),
    ("L", 24, 54, 1, "SW6END1"), ("L", 4, 68, 1, "WW4END2"), ("R", 19, 73, 0, "SW6END1"),
    ("R", 31, 83, 0, "WW4END2"), ("R", 19, 90, 1, "NW6END2"), ("R", 31, 96, 1, "SW6END1"),
)
RESET_TRANSFER = (
    ("L", 16, 110, 0, "SW6END1"), ("L", 24, 117, 0, "WW4END2"),
    ("L", 12, 123, 1, "SW6END1"), ("L", 24, 131, 1, "WW4END2"),
)
PROFILES = {"clock": (CLOCK_CHOICES, 188), "reset-pilot": (RESET_PILOT, 191), "reset-transfer": (RESET_TRANSFER, 193)}
INTERMEDIATE_RELOCATION = (
    ("SLICE_X25Y103", "D", "SLICE_X17Y104", "INT_L_X12Y104", "CLK_L0", "INT_L_X14Y100", "NW6BEG0", "SW6END_N0_3"),
    ("SLICE_X49Y8", "C", "SLICE_X48Y9", "INT_R_X31Y9", "CLK1", "INT_R_X31Y9", "FAN_ALT5", "BYP_BOUNCE1"),
    ("SLICE_X41Y140", "D", "SLICE_X41Y141", "INT_L_X26Y141", "CLK_L0", "INT_R_X31Y141", "LH0", "EE4END3"),
    ("SLICE_X19Y141", "A", "SLICE_X16Y136", "INT_L_X12Y136", "CLK_L1", "INT_R_X13Y140", "SW6BEG0", "EE4END0"),
    ("SLICE_X27Y121", "C", "SLICE_X29Y117", "INT_R_X19Y117", "CLK0", "INT_R_X21Y121", "SW6BEG2", "EE4END2"),
    ("SLICE_X33Y42", "D", "SLICE_X28Y46", "INT_R_X19Y46", "CLK1", "INT_R_X21Y50", "SW6BEG2", "NW6END3"),
)


def site_names(grid, tile):
    return sorted(grid.gridinfo_at_tilename(tile).sites, key=lambda name: int(name.split("_X")[1].split("Y")[0]))


def fixture(grid, profile):
    tiles = set(grid.tiles())
    choices, seed = PROFILES[profile]
    rng = Random(seed)
    clock_mode = profile == "clock"
    netlist = ["module fabric_clock_probe(input clk, switch0, switch1, output led);",
               f"    wire [{len(choices)-1}:0] state;"]
    routes = ["net\tdriver\tsink\ttile\tmux\tsource"]
    placements = ["net\tdriver_site\tsink_site"]
    for index, (side, x, y, mux, source) in enumerate(choices):
        net, driver, sink = f"{'clock' if clock_mode else 'reset'}{index}", f"launch{index}", f"capture{index}"
        sink_site = site_names(grid, f"CLBLL_{side}_X{x}Y{y}")[1-mux]
        if profile == "reset-transfer":
            distances = (4, 3, 5, 2)
            driver_y = y + (4 if source == "SW6END1" else 0)
            types = ((kind, orientation) for kind in ("CLBLL", "CLBLM") for orientation in ("L", "R"))
        else:
            east = (source == "ER1END1" or (source != "WR1END1" and side == "R")) if clock_mode else side == "R"
            distances = (2, 1, 3, 4) if east else (-2, -1, -3, -4)
            driver_y = y
            types = ((kind, orientation) for orientation in ("L", "R") for kind in ("CLBLL", "CLBLM"))
        types = tuple(types)
        driver_tile = next(tile for distance in distances for kind, orientation in types
                           if (tile := f"{kind}_{orientation}_X{x+distance}Y{driver_y}") in tiles)
        driver_site = site_names(grid, driver_tile)[index % 2]
        selector = f"{'CLK' if clock_mode else 'CTRL'}{'_L' if side == 'L' else ''}{mux}"
        routes.append("\t".join((net, driver, sink, f"INT_{side}_X{x}Y{y}", selector, source)))
        placements.append("\t".join((net, driver_site, sink_site)))
        init = rng.choice((1, 2, 4, 6, 7, 8, 9, 11, 13, 14))
        clock, data, reset = (net, "clk", "1'b0") if clock_mode else ("clk", "switch0", net)
        netlist.extend((
            f"    wire {net};",
            f'    (* LOC="{driver_site}", BEL="A6LUT", DONT_TOUCH="TRUE" *)',
            f"    LUT2 #(.INIT(4'h{init:x})) {driver} (.I0(switch0), .I1(switch1), .O({net}));",
            f'    (* LOC="{sink_site}", BEL="AFF", DONT_TOUCH="TRUE" *)',
            f"    FDRE {sink} (.C({clock}), .CE(1'b1), .D({data}), .R({reset}), .Q(state[{index}]));",
        ))
    netlist.extend(("    assign led=^state;", "endmodule"))
    return {"imux_bank.v": "\n".join(netlist) + "\n", "choices.tsv": "\n".join(routes) + "\n",
            "placements.tsv": "\n".join(placements) + "\n"}


def intermediate_fixture():
    netlist = ["module fabric_clock_probe(input clk, switch0, switch1, output led);",
               f"    wire [{len(INTERMEDIATE_RELOCATION) - 1}:0] state, reserved;"]
    routes = ["net\tdriver\tsink\ttile\tmux\tsource"]
    placements = ["net\tdriver_site\tsink_site"]
    intermediate = ["net\ttile\tdestination\tsource"]
    for index, (driver_site, letter, sink_site, sink_tile, selector, tile, destination, source) in enumerate(
            INTERMEDIATE_RELOCATION):
        net, driver, sink = f"clock{index}", f"launch{index}", f"capture{index}"
        routes.append("\t".join((net, driver, sink, sink_tile, selector, source)))
        placements.append("\t".join((net, driver_site, sink_site)))
        intermediate.append("\t".join((net, tile, destination, source)))
        netlist.extend((
            f"    wire {net};",
            f'    (* LOC="{driver_site}", BEL="{letter}6LUT", DONT_TOUCH="TRUE" *)',
            f"    LUT2 #(.INIT(4'ha)) {driver} (.I0(switch0), .I1(switch1), .O({net}));",
            f'    (* LOC="{driver_site}", BEL="{letter}5FF", DONT_TOUCH="TRUE" *)',
            f"    FDRE occupy{index} (.C(clk), .CE(1'b1), .D(switch1), .R(1'b0), .Q(reserved[{index}]));",
            f'    (* LOC="{sink_site}", BEL="AFF", DONT_TOUCH="TRUE" *)',
            f"    FDRE {sink} (.C({net}), .CE(1'b1), .D(clk), .R(1'b0), .Q(state[{index}]));",
        ))
    netlist.extend(("    assign led = ^state ^ ^reserved;", "endmodule"))
    return {"imux_bank.v": "\n".join(netlist) + "\n", "choices.tsv": "\n".join(routes) + "\n",
            "placements.tsv": "\n".join(placements) + "\n", "intermediate.tsv": "\n".join(intermediate) + "\n"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--profile", choices=(*PROFILES, "intermediate-relocation"), default="clock")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if args.profile == "intermediate-relocation":
        files = intermediate_fixture()
    else:
        grid = Database(str(xc7target.database(args.openxc7)), PART).grid()
        files = fixture(grid, args.profile)
    write_files(args.output, files)


if __name__ == "__main__":
    main()
