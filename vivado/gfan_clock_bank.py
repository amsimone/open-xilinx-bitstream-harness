#!/usr/bin/env python3
"""Generate two complementary Basys 3 clock-to-fabric fixtures."""

import argparse
from pathlib import Path

from slicem_wide_ram import write_files


ROWS = (101, 107, 113, 119, 126, 136)


def generate(directory, left_gfan, right_gfan):
    verilog = [
        "module gfan_clock_bank(input wire clk, switch0, switch1, output wire led);",
        "    wire [11:0] results;",
        "    assign led = ^results;",
    ]
    choices = ["net\tbuffer\tsink\tpin\ttile\tgfan\tchannel"]
    sites = ((17, "L", 12, left_gfan), (19, "R", 13, right_gfan))
    for pair, row in enumerate(ROWS):
        for offset, (slice_x, side, tile_x, gfan) in enumerate(sites):
            channel = 2 * pair + offset
            pin = "A3" if gfan == 0 else "A6"
            init = 6 if offset == 0 else 9
            net = f"clock_{channel:02d}"
            buffer = f"buffer_{channel:02d}"
            sink = f"sink_{channel:02d}"
            verilog.extend((
                f"    wire {net};",
                f'    (* LOC = "BUFGCTRL_X0Y{channel}", DONT_TOUCH = "TRUE" *)',
                f"    BUFG {buffer} (.I(clk), .O({net}));",
                f'    (* LOC = "SLICE_X{slice_x}Y{row}", BEL = "A6LUT", DONT_TOUCH = "TRUE" *)',
                f"    LUT2 #(.INIT(4'h{init:x})) {sink} "
                f"(.I0({net}), .I1(switch{offset}), .O(results[{channel}]));",
            ))
            choices.append(f"{net}\t{buffer}\t{sink}\t{pin}\tINT_{side}_X{tile_x}Y{row}\tGFAN{gfan}\t{channel}")
    write_files(directory, {
        "probe.v": "\n".join([*verilog, "endmodule", ""]),
        "choices.tsv": "\n".join(choices) + "\n",
    })
    (directory / "imux_bank.v").symlink_to("probe.v")
    (directory / "placements.tsv").symlink_to("choices.tsv")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir()
    generate(args.output / "a", 0, 1)
    generate(args.output / "b", 1, 0)
    print("Prepared two complementary 12-buffer clock-to-fabric fixtures")


if __name__ == "__main__":
    main()
