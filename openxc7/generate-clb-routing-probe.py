#!/usr/bin/env python3
"""Generate a Basys 3 fabric probe placed in one CLB tile type."""

import argparse
from collections import defaultdict
from pathlib import Path
from random import Random

from prjxray.db import Database

from prjxray_corrections import PART


TOPS = {"CLBLL_R": "right_clb_probe", "CLBLL_L": "left_clbll_l_probe",
        "CLBLM_L": "left_clblm_l_probe", "CLBLM_R": "right_clblm_r_probe"}
MIXED_TYPES = ("CLBLL_L", "CLBLM_L", "CLBLL_R", "CLBLM_R")


def placements(grid, size, variant, tile_type):
    groups = defaultdict(list)
    for tile in grid.tiles():
        if tile.startswith(f"{tile_type}_"):
            left, right = sorted(grid.gridinfo_at_tilename(tile).sites)
            column, row = map(int, left.split("X", 1)[1].split("Y", 1))
            groups[column, row // 50].append((row, tile, left, right))
    result = []
    for _, group in sorted(groups.items()):
        ordered = sorted(group)
        if len(ordered) < size:
            raise ValueError(f"The chosen group size exceeds the available {tile_type} tiles")
        subset = [ordered[index * len(ordered) // size] for index in range(size)]
        result.extend((tile, left if (index + variant) % 2 else right)
                      for index, (_, tile, left, right) in enumerate(subset))
    return result


def verilog(pairs, size, variant, top):
    rng = Random(9000 + variant)
    lines = [f"module {top}(input wire clk, switch0, switch1, output wire [3:0] led);",
             f"    wire [{len(pairs) - 1}:0] state, next_state;"]
    for index, (_, site) in enumerate(pairs):
        slot = "ABCD"[index % 4]
        group, lane = divmod(index, size)
        start = group * size
        values = [f"state[{start + (lane + offset) % size}]" for offset in (1, 2, 3, 5, 7, 9)]
        if lane == 0:
            values[0] = "switch0"
        elif lane == 1:
            values[1] = "switch1"
        ports = ", ".join(f".I{pin}({net})" for pin, net in enumerate(values))
        lines.append(f'    (* BEL = "{site}/{slot}6LUT" *) LUT6 #(.INIT(64\'h{rng.getrandbits(64):016x}))'
                     f" lut_{index} ({ports}, .O(next_state[{index}]));")
        lines.append(f'    (* BEL = "{site}/{slot}FF" *) FDRE #(.INIT(1\'b{index % 2})) ff_{index} '
                     f"(.C(clk), .CE(1'b1), .D(next_state[{index}]), .R(1'b0), .Q(state[{index}]));")
    for output in range(4):
        taps = [f"state[{start + output}]" for start in range(0, len(pairs), size)]
        lines.append(f"    assign led[{output}] = " + " ^ ".join(taps) + ";")
    return "\n".join([*lines, "endmodule", ""])


def mixed_probe(grid, size, variant):
    modules, pairs = [], []
    lines = ["module mixed_clb_probe(input wire clk, switch0, switch1, output wire [3:0] led);"]
    for index, tile_type in enumerate(MIXED_TYPES):
        placed = placements(grid, size, variant, tile_type)
        modules.append(verilog(placed, size, variant, f"probe_{index}"))
        pairs.extend(placed)
        lines.append(f"    wire [3:0] taps_{index};")
    for index in range(len(MIXED_TYPES)):
        lines.append(f"    probe_{index} group_{index}(clk, switch0, switch1, taps_{index});")
    taps = " ^ ".join(f"taps_{index}" for index in range(len(MIXED_TYPES)))
    lines.extend((f"    assign led = {taps};", "endmodule", ""))
    return pairs, "\n".join(["\n".join(lines), *modules])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--per-group", type=int, choices=range(10, 51), required=True, metavar="10..50")
    parser.add_argument("--variant", type=int, default=1)
    parser.add_argument("--tile-type", choices=(*TOPS, "all"), default="CLBLL_R")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    grid = Database(str(args.openxc7 / "share/prjxray-db/artix7"), PART).grid()
    if args.tile_type == "all":
        pairs, source = mixed_probe(grid, args.per_group, args.variant)
    else:
        pairs = placements(grid, args.per_group, args.variant, args.tile_type)
        source = verilog(pairs, args.per_group, args.variant, TOPS[args.tile_type])
    args.output.mkdir()
    (args.output / "probe.v").write_text(source)
    (args.output / "placements.tsv").write_text("tile\tsite\n" + "".join(f"{tile}\t{site}\n" for tile, site in pairs))
    print(f"Prepared {len(pairs)} placed {args.tile_type} LUT and flip-flop pairs")


if __name__ == "__main__":
    main()
