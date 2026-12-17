#!/usr/bin/env python3
"""Generate a placed Basys 3 routing probe."""

import argparse
from collections import defaultdict
import csv
import gzip
from pathlib import Path
from random import Random

from prjxray.db import Database
from prjxray.grid_types import BlockType

from prjxray_corrections import PART
import xc7target


TOPS = {"CLBLL_R": "right_clb_probe", "CLBLL_L": "left_clbll_l_probe",
        "CLBLM_L": "left_clblm_l_probe", "CLBLM_R": "right_clblm_r_probe"}
MIXED_TYPES = ("CLBLL_L", "CLBLM_L", "CLBLL_R", "CLBLM_R")
DEFAULT_TAPS = (1, 2, 3, 5, 7, 9)


def int_candidate_scores(grid, positions):
    windows = {tile: grid.gridinfo_at_tilename(tile).bits[BlockType.CLB_IO_CLK]
               for tile in grid.tiles() if tile.startswith(("INT_L_X", "INT_R_X"))}
    covered = {(window.base_address + offset, word)
               for window in windows.values() for offset in range(window.frames)
               for word in range(window.offset, window.offset + window.words)}
    word_scores = {}
    with gzip.open(positions, "rt") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            coord = int(row["frame"], 16), int(row["word"])
            if coord in covered:
                verified = int(row["controlled"], 16) | int(row["vivado_corroborated"], 16)
                word_scores[coord] = (int(row["xray_candidate"], 16) & ~verified).bit_count()
    if word_scores.keys() != covered:
        raise ValueError("The position ledger does not cover the Basys 3 interconnect windows")
    return {tile: sum(word_scores[window.base_address + offset, word]
                      for offset in range(window.frames) for word in range(window.offset, window.offset + window.words))
            for tile, window in windows.items()}


def placements(grid, size, variant, tile_type, row_offset, int_scores=None):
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
        interval = [index * len(ordered) // size for index in range(size + 1)]
        offset = row_offset % len(ordered)
        candidates = ordered[offset:] + ordered[:offset]
        if int_scores is None:
            subset = sorted(candidates[index] for index in interval[:-1])
        else:
            side = tile_type.rsplit("_", 1)[1]

            def score(entry):
                location = entry[1].rsplit("_", 1)[1]
                return int_scores[f"INT_{side}_{location}"]

            ranges = zip(interval[:-1], interval[1:], strict=True)
            subset = sorted(max(candidates[start:end], key=score) for start, end in ranges)
        result.extend((tile, left if (index + variant) % 2 else right)
                      for index, (_, tile, left, right) in enumerate(subset))
    return result


def verilog(pairs, size, variant, top, tap_offsets, cross_group=None, control_taps=None, opposite_groups=None):
    rng = Random(9000 + variant)
    lines = [f"module {top}(input wire clk, switch0, switch1, output wire [3:0] led);",
             f"    wire [{len(pairs) - 1}:0] state, next_state;"]
    for index, (_, site) in enumerate(pairs):
        slot = "ABCD"[index % 4]
        group, lane = divmod(index, size)
        start = group * size
        values = [f"state[{start + (lane + offset) % size}]" for offset in tap_offsets]
        if cross_group is not None:
            neighbor = cross_group[group] * size
            values[-2:] = [f"state[{neighbor + (lane + offset) % size}]" for offset in tap_offsets[-2:]]
        if opposite_groups is not None and lane % 3 == 0:
            opposite = opposite_groups[group] * size
            values[-1] = f"state[{opposite + (lane + tap_offsets[-1]) % size}]"
        if lane == 0:
            values[0] = "switch0"
        elif lane == 1:
            values[1] = "switch1"
        ports = ", ".join(f".I{pin}({net})" for pin, net in enumerate(values))
        lines.append(f'    (* BEL = "{site}/{slot}6LUT" *) LUT6 #(.INIT(64\'h{rng.getrandbits(64):016x}))'
                     f" lut_{index} ({ports}, .O(next_state[{index}]));")
        enable, reset = "1'b1", "1'b0"
        if control_taps is not None:
            enable, reset = (f"state[{start + (lane + offset) % size}]" for offset in control_taps)
        lines.append(f'    (* BEL = "{site}/{slot}FF" *) FDRE #(.INIT(1\'b{index % 2})) ff_{index} '
                     f"(.C(clk), .CE({enable}), .D(next_state[{index}]), .R({reset}), .Q(state[{index}]));")
    for output in range(4):
        taps = [f"state[{start + output}]" for start in range(0, len(pairs), size)]
        lines.append(f"    assign led[{output}] = " + " ^ ".join(taps) + ";")
    return "\n".join([*lines, "endmodule", ""])


def mixed_probe(grid, size, variant, row_offset, tap_offsets, across_columns, control_taps,
                int_scores=None, across_clock_regions=False):
    placements_by_type = [placements(grid, size, variant, tile_type, row_offset, int_scores) for tile_type in MIXED_TYPES]
    pairs = [pair for selected in placements_by_type for pair in selected]
    if across_columns:
        groups = defaultdict(list)
        for group, (tile, _) in enumerate(pairs[::size]):
            kind, _, _ = tile.rpartition("_X")
            where = grid.loc_of_tilename(tile)
            row = int(tile.rsplit("Y", 1)[1]) // 50
            groups[row].append((where.grid_x, kind, group))
        neighbors = {}
        for columns in groups.values():
            for x, kind, group in columns:
                _, neighbors[group] = min((abs(x - other), index) for other, family, index in columns if kind != family)
        opposite_groups = None
        if across_clock_regions:
            opposite_groups = {}
            for row, columns in groups.items():
                opposite = [(x, group) for region, entries in groups.items() if region != row
                            for x, _, group in entries]
                for x, _, group in columns:
                    _, opposite_groups[group] = min((abs(x - other), index) for other, index in opposite)
        return pairs, verilog(pairs, size, variant, "mixed_clb_probe", tap_offsets, neighbors,
                              control_taps, opposite_groups)
    modules = [verilog(selected, size, variant, f"probe_{index}", tap_offsets, control_taps=control_taps)
               for index, selected in enumerate(placements_by_type)]
    lines = ["module mixed_clb_probe(input wire clk, switch0, switch1, output wire [3:0] led);"]
    for index in range(len(MIXED_TYPES)):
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
    parser.add_argument("--row-offset", type=int, default=0, help="rotate the sampled rows within each column group")
    parser.add_argument("--tap-offsets", type=int, nargs=6, default=DEFAULT_TAPS,
                        help="six distinct destination offsets within each group")
    parser.add_argument("--across-columns", action="store_true",
                        help="Drive two LUT inputs from the nearest column of a different CLB type in the same clock row")
    parser.add_argument("--across-clock-regions", action="store_true",
                        help="Drive one LUT input in every third lane from another clock row")
    parser.add_argument("--control-taps", type=int, nargs=2, metavar=("ENABLE", "RESET"),
                        help="Drive the flip-flop enables and resets from these two offsets within each group")
    parser.add_argument("--device-positions", type=Path, metavar="LEDGER_TSV_GZ",
                        help="Prefer rows beside interconnect with more candidate positions awaiting independent checks")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if len(set(args.tap_offsets)) != 6 or any(not 0 < offset < args.per_group for offset in args.tap_offsets):
        parser.error("tap offsets must be distinct and between 1 and the group size minus one")
    if args.across_columns and args.tile_type != "all":
        parser.error("cross-column taps require --tile-type all")
    if args.across_clock_regions and not args.across_columns:
        parser.error("cross-clock-region taps require --across-columns")
    if args.control_taps is not None and (len(set(args.control_taps)) != 2 or
                                         any(not 0 < offset < args.per_group for offset in args.control_taps)):
        parser.error("enable and reset offsets must be distinct and between 1 and the group size minus one")
    grid = Database(str(xc7target.database(args.openxc7)), PART).grid()
    int_scores = int_candidate_scores(grid, args.device_positions) if args.device_positions else None
    if args.tile_type == "all":
        pairs, source = mixed_probe(grid, args.per_group, args.variant, args.row_offset, args.tap_offsets,
                                    args.across_columns, args.control_taps, int_scores, args.across_clock_regions)
    else:
        pairs = placements(grid, args.per_group, args.variant, args.tile_type, args.row_offset, int_scores)
        source = verilog(pairs, args.per_group, args.variant, TOPS[args.tile_type], args.tap_offsets,
                         control_taps=args.control_taps)
    args.output.mkdir()
    (args.output / "probe.v").write_text(source)
    (args.output / "placements.tsv").write_text("tile\tsite\n" + "".join(f"{tile}\t{site}\n" for tile, site in pairs))
    print(f"Prepared {len(pairs)} placed {args.tile_type} LUT and flip-flop pairs")


if __name__ == "__main__":
    main()
