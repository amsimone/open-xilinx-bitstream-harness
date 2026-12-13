#!/usr/bin/env python3
"""Generate complementary Basys 3 clock-to-fabric or flip-flop clock fixtures."""

import argparse
from pathlib import Path

from slicem_wide_ram import write_files


ROWS = (101, 107, 113, 119, 126, 136)
CLOCK_ROWS = (102, 108, 114, 120, 127, 137)


def generate(directory, left_selector, right_selector, clock_pins=False):
    top = "local_clock_bank" if clock_pins else "gfan_clock_bank"
    verilog = [
        f"module {top}(input wire clk, switch0, switch1, output wire led);",
        "    wire [11:0] results;",
        "    assign led = ^results;",
    ]
    label = "selector" if clock_pins else "gfan"
    choices = [f"net\tbuffer\tsink\tpin\ttile\t{label}\tchannel"]
    sites = ((17, "L", 12, left_selector), (19, "R", 13, right_selector))
    for pair, row in enumerate(CLOCK_ROWS if clock_pins else ROWS):
        for offset, (slice_x, side, tile_x, selector) in enumerate(sites):
            channel = 2 * pair + offset
            prefix = "clk" if clock_pins else "clock"
            net = f"{prefix}_{channel:02d}"
            buffer = f"buffer_{channel:02d}"
            sink = f"sink_{channel:02d}"
            verilog.extend((
                f"    wire {net};",
                f'    (* LOC = "BUFGCTRL_X0Y{channel}", DONT_TOUCH = "TRUE" *)',
                f"    BUFG {buffer} (.I(clk), .O({net}));",
            ))
            if clock_pins:
                pin = "CK"
                mux = f"CLK{'_L' if side == 'L' else ''}{selector}"
                verilog.extend((
                    f'    (* LOC = "SLICE_X{slice_x - selector}Y{row}", BEL = "AFF", DONT_TOUCH = "TRUE" *)',
                    f"    FDRE #(.INIT(1'b{offset})) {sink} (.C({net}), .CE(1'b1), .D(switch{offset}), "
                    f".R(1'b0), .Q(results[{channel}]));",
                ))
            else:
                pin = "A3" if selector == 0 else "A6"
                mux = f"GFAN{selector}"
                init = 6 if offset == 0 else 9
                verilog.extend((
                    f'    (* LOC = "SLICE_X{slice_x}Y{row}", BEL = "A6LUT", DONT_TOUCH = "TRUE" *)',
                    f"    LUT2 #(.INIT(4'h{init:x})) {sink} "
                    f"(.I0({net}), .I1(switch{offset}), .O(results[{channel}]));",
                ))
            choices.append(f"{net}\t{buffer}\t{sink}\t{pin}\tINT_{side}_X{tile_x}Y{row}\t{mux}\t{channel}")
    write_files(directory, {
        "probe.v": "\n".join([*verilog, "endmodule", ""]),
        "choices.tsv": "\n".join(choices) + "\n",
    })
    (directory / "imux_bank.v").symlink_to("probe.v")
    (directory / "placements.tsv").symlink_to("choices.tsv")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--clock-pins", action="store_true", help="drive flip-flop clock pins through the local CLK selectors")
    args = parser.parse_args()
    args.output.mkdir()
    generate(args.output / "a", 0, 1, args.clock_pins)
    generate(args.output / "b", 1, 0, args.clock_pins)
    print("Prepared two complementary 12-buffer clock fixtures")


if __name__ == "__main__":
    main()
