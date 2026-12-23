#!/usr/bin/env python3
"""Check what the block RAM content, look-up table and register rows mean, on random designs of a part (XC7_PART).

generate writes designs with random contents, for random_probe.tcl. check then computes from the settings and the
placement which rows must match and which must not, for every content bit and register field, and compares.
The look-up tables have locked pins, so INIT reaches the bitstream without a permutation.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
import re

from account_set_positions import tables
from generate_hard_block_probes import Design
from slicem_wide_ram import json_text, read_stream
from verify_upstream_update import database
import xc7target

LOCK = '(* DONT_TOUCH = "TRUE", LOCK_PINS = "I0:A1, I1:A2, I2:A3, I3:A4, I4:A5, I5:A6" *)'
CLEARS = {"FDRE": "R", "FDSE": "S", "FDCE": "CLR", "FDPE": "PRE", "LDCE": "CLR", "LDPE": "PRE"}


def generate(folder, seed):
    d, contents = Design(f"contents-{seed}", xc7target.PART), {}
    r = d.random
    for i in range(24):
        kind, words, parity = ("RAMB36E1", 0x80, 0x10) if i < 16 else ("RAMB18E1", 0x40, 0x08)
        big = kind == "RAMB36E1"
        s = {f"INIT_{n:02X}": d.value(256) for n in range(words)} | {f"INITP_{n:02X}": d.value(256) for n in range(parity)}
        s |= {"RAM_MODE": "TDP", "READ_WIDTH_A": 36 if big else 18, "DOA_REG": r.choice([0, 1])}
        pins = {"CLKARDCLK": "clock", "ENARDEN": d.state(), "REGCEAREGCE": "1'b1", "RSTRAMARSTRAM": "1'b0", "RSTREGARSTREG": "1'b0",
                "ADDRARDADDR": f"{{1'b1, {d.state(10)}, 5'b11111}}" if big else f"{{{d.state(10)}, 4'b1111}}", "WEA": "4'b0" if big else "2'b0", "WEBWE": "8'b0" if big else "4'b0",
                "ENBWREN": "1'b0", "CLKBWRCLK": "1'b0", "DOADO": d.wire(f"memory{i}_q", 32 if big else 16), "DOPADOP": d.wire(f"memory{i}_p", 4 if big else 2)}
        d.cell(kind, f"memory{i}", s, pins)
        contents[f"memory{i}"] = {"primitive": kind} | s
    for i in range(600):
        value = d.value(64)
        pins = ", ".join([f".I{n}({d.state()})" for n in range(6)] + [f".O({d.wire(f'table{i}_o')})"])
        d.body.append(f"    {LOCK} LUT6 #(.INIT({value})) table{i} ({pins});")
        contents[f"table{i}"] = {"primitive": "LUT6", "INIT": value}
    for i in range(600):
        kind = r.choice(list(CLEARS))
        gate = "G" if kind.startswith("LD") else "C"
        s = {"INIT": r.choice(["1'b0", "1'b1"]), f"IS_{gate}_INVERTED": r.choice(["1'b0", "1'b1"])}
        d.cell(kind, f"register{i}", s, {gate: r.choice(["clock", "slow"]), "GE" if gate == "G" else "CE": "1'b1", CLEARS[kind]: d.state(), "D": d.state(), "Q": d.wire(f"register{i}_q")})
        contents[f"register{i}"] = {"primitive": kind} | s
    d.choices = {}
    d.write(folder)
    (folder / "contents.json").write_text(json.dumps(contents, indent=1) + "\n")


def expected(contents, placed, tile_of, grid):
    """Yields (tile, block, row, whether the row must match)."""
    bit = lambda text: int(text.split("'h")[1] if "'h" in text else text.split("'b")[1], 16)
    for name, s in contents.items():
        _, site, bel = placed[name]
        tile, kind = tile_of[site], s["primitive"]
        x, y = map(int, re.search(r"X(\d+)Y(\d+)", site).groups())
        if kind.startswith("RAMB"):
            for field, value in s.items():
                found = re.fullmatch(r"(INITP?)_(..)", field)
                if not found:
                    continue
                start, value = int(found[2], 16) * 256, bit(value)
                for i in range(256):
                    place = start + i
                    half, index = (place % 2, place // 2) if kind == "RAMB36E1" else (y % 2, place)
                    yield tile, "BLOCK_RAM", f"RAMB18_Y{half}.{found[1]}_{index // 256:02X}[{index % 256:03d}]", bool(value >> i & 1)
            continue
        slice_name = f"{bel.split('.')[0]}_X{x % 2}"
        letter = re.search(r"\.([ABCD])", bel)[1]
        if kind == "LUT6":
            for i in range(64):
                yield tile, "CLB_IO_CLK", f"{slice_name}.{letter}LUT.INIT[{i:02d}]", bool(bit(s["INIT"]) >> i & 1)
            continue
        flop, latch = bel.split(".")[1], kind.startswith("LD")
        yield tile, "CLB_IO_CLK", f"{slice_name}.{flop}.ZINI", not bit(s["INIT"])
        yield tile, "CLB_IO_CLK", f"{slice_name}.{flop}.ZRST", kind in ("FDRE", "FDCE", "LDCE")
        yield tile, "CLB_IO_CLK", f"{slice_name}.LATCH", latch
        yield tile, "CLB_IO_CLK", f"{slice_name}.FFSYNC", kind in ("FDRE", "FDSE")
        # A latch is transparent while its gate is high, a register loads on the rising edge: the stored inversion is the opposite one.
        yield tile, "CLB_IO_CLK", f"{slice_name}.CLKINV", bool(bit(s["IS_G_INVERTED" if latch else "IS_C_INVERTED"])) != latch


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("phase", choices=("generate", "check"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--seeds", type=int, nargs="+", default=[1, 2])
    parser.add_argument("--repository", type=Path)
    parser.add_argument("--revision")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if args.phase == "generate":
        args.run.mkdir()
        for seed in args.seeds:
            generate(args.run / f"contents-{seed}", seed)
        return
    family, layout, report = xc7target.family(), xc7target.part_yaml(args.openxc7), {}
    grid = json.loads(database(args.repository, args.revision, f"{xc7target.fabric(args.openxc7)}/tilegrid.json", family))
    rows = tables(args.repository, args.revision, {t["type"] for t in grid.values()}, family)
    table = {(kind, block, row[0].split(".", 1)[1]): row for kind, blocks in rows.items() for block, features in blocks.items() for row in features}
    tile_of = {site: name for name, tile in grid.items() for site in tile["sites"]}
    kinds, reached = Counter(), {}
    for folder in sorted(args.run.glob("contents-*")):
        have = {(int(frame, 16), word * 32 + bit) for frame, word, bit in read_stream(args.openxc7, layout, folder / "reference.bit")}
        placed = {fields[0]: fields[1:] for fields in (line.split("\t") for line in (folder / "reference-cells.tsv").read_text().splitlines())}
        compared, wrong, absent = Counter(), Counter(), set()
        for tile, block, row, wanted in expected(json.loads((folder / "contents.json").read_text()), placed, tile_of, grid):
            kind, area = grid[tile]["type"], grid[tile]["bits"][block]
            group = re.sub(r"_X\d|_Y\d|\[\d+\]|_[0-9A-F]{2}(?=\[)|^\w+?\.(?=[A-D]5?FF|[A-D]LUT)", "", row)
            if (kind, block, row) not in table:
                absent.add(f"{kind}.{row}")
                continue
            _, ones, zeros = table[kind, block, row]
            base, start = int(area["baseaddr"], 16), area["offset"] * 32
            match = all((base + m, start + b) in have for m, b in ones) and not any((base + m, start + b) in have for m, b in zeros)
            compared[group] += 1
            wrong[group] += match != wanted
            reached.setdefault((kind, block, row), set()).add(wanted)
        report[folder.name] = {"compared": dict(sorted(compared.items())), "wrong": {k: v for k, v in sorted(wrong.items()) if v}, "rows_absent": sorted(absent)}
    for (kind, block, _), values in reached.items():
        kinds[f"{kind} {block}"] += values == {True, False}
    print(json_text({"part": xc7target.PART, "rows_seen_both_ways": dict(sorted(kinds.items())), "designs": report}), end="")


if __name__ == "__main__":
    main()
