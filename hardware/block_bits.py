#!/usr/bin/env python3
"""Compute the setting bits of the blocks of block_bench.py from the definitions, and put them into the routed design of a variant.

All positions that a setting of these blocks owns are cleared first, so nothing of the settings in the given bitstream is left. The
result is compared with that bitstream and written with xc7-bitstream. Part in XC7_PART.

Rules that the database does not state, measured with Vivado 2026.2:
- ZINIT_A[17] to ZINIT_A[0] hold bits 0 to 17 of INIT_A, in reverse. The same holds for B and for ZSRVAL.
- In a RAMB18E1 with a read width of 9, bits 8 and 16 change places. In a RAMB36E1 the two halves take the even and the odd bits. With
  a read width of 18 the bits 16 and 17 move to the first parity places and those above move down by one place in their half. With a
  width of 9 the same happens to bit 8, in the even half only.
- The rows BRAM36_READ_WIDTH_A_1 and alike match for a width of 9 as well.
- WRITE_FIRST sets the NO_CHANGE row in SDP mode and in a FIFO.
- The register clocks have their own inversion only while the output register is in use, and port B only in TDP mode.
- An asynchronous FIFO stores ALMOST_FULL_OFFSET + 1. With FIRST_WORD_FALL_THROUGH it stores ALMOST_EMPTY_OFFSET - 1.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / "vivado"))
from block_bench import FIXED, number
from fasm_to_ledger import Rows
from field_supplement import FIFO_CODES, PHY_FIFO, dsp_positions
from patch_routes import ledger
from slicem_wide_ram import read_stream
import xc7target


def bits(value, count):
    value = number(value)
    return [value >> i & 1 for i in range(count)]


def half_ram(s, port_a, port_b, contents, simple=False):
    """Rows of one RAMB18 half that match. port_a and port_b hold (read width, write width, INIT, SRVAL) as the half sees them.

    simple: SDP mode or a FIFO."""
    result = {"IN_USE"}
    for port, (read, write, init, srval) in (("A", port_a), ("B", port_b)):
        clock, regclock, enable = ("CLKARDCLK", "REGCLKARDRCLK", "ENARDEN") if port == "A" else ("CLKBWRCLK", "REGCLKB", "ENBWREN")
        reset = {"A": ("RSTRAMARSTRAM", "RSTREGARSTREG"), "B": ("RSTRAMB", "RSTREGB")}[port]
        result |= {f"{kind}_WIDTH_{port}_{width}" for kind, width in (("READ", read), ("WRITE", write)) if width}
        if s[f"DO{port}_REG"]:
            result.add(f"DO{port}_REG")
        result.add(f"RSTREG_PRIORITY_{port}_{s[f'RSTREG_PRIORITY_{port}']}")
        if s[f"WRITE_MODE_{port}"] != "WRITE_FIRST":
            result.add(f"WRITE_MODE_{port}_{s[f'WRITE_MODE_{port}']}")
        elif simple:
            result.add(f"WRITE_MODE_{port}_NO_CHANGE")
        result |= {f"ZINV_{pin}" for pin in (clock, enable, *reset) if not number(s.get(f"IS_{pin}_INVERTED", 0))}
        if not number(s.get(f"IS_{clock}_INVERTED", 0)) and s[f"DO{port}_REG"] and not (simple and port == "B"):
            result.add(f"ZINV_{regclock}")
        result |= {f"ZINIT_{port}[{17 - i}]" for i, bit in enumerate(init) if not bit} | {f"ZSRVAL_{port}[{17 - i}]" for i, bit in enumerate(srval) if not bit}
    result.add("RDADDR_COLLISION_HWCONFIG_DELAYED_WRITE")
    return result | contents


def split(word, width):
    """The two halves of a 36-bit value for a read width: data bits alternate between them, and so do the parity bits."""
    halves = [[word[2 * i + half] for i in range(18)] for half in (0, 1)]
    for half, place in {9: ((0, 4),), 18: ((0, 8), (1, 8))}.get(width, ()):
        halves[half].insert(16, halves[half].pop(place))
    return halves


def single(word, width):
    """The same for the 18-bit value of a RAMB18E1."""
    if width == 9:
        word[8], word[16] = word[16], word[8]
    return word


def contents_of(s, big):
    result = (set(), set())
    for name, value in s.items():
        found = re.fullmatch(r"(INITP?)_([0-9A-F]{2})", name)
        for i, bit in enumerate(bits(value, 256)) if found else ():
            place = int(found[2], 16) * 256 + i
            half, index = (place % 2, place // 2) if big else (0, place)
            if bit:
                result[half].add(f"{found[1]}_{index // 256:02X}[{index % 256}]")
    return result


def ram_rows(block, s):
    """{row prefix: matching rows} of a RAMB36E1 or of a RAMB18E1 with the prefix of half 0."""
    if block == "ram18":
        port = lambda p: (s[f"READ_WIDTH_{p}"], s[f"WRITE_WIDTH_{p}"], *(single(bits(s[f"{name}_{p}"], 18), s[f"READ_WIDTH_{p}"]) for name in ("INIT", "SRVAL")))
        return {"RAMB18_Y0": half_ram(s, port("A"), port("B"), contents_of(s, False)[0])}
    whole, result = {"RAM_EXTENSION_A_NONE_OR_UPPER", "RAM_EXTENSION_B_NONE_OR_UPPER"}, {}
    for kind in ("READ", "WRITE"):
        whole |= {f"BRAM36_{kind}_WIDTH_{p}_1" for p in "AB" if s[f"{kind}_WIDTH_{p}"] in (1, 9)}
    whole |= {name for name in ("EN_ECC_READ", "EN_ECC_WRITE") if s.get(name) == "TRUE"}
    narrow = lambda width: 18 if width == 72 else max(width // 2, 1)
    contents = contents_of(s, True)
    for half in (0, 1):
        wide = s["READ_WIDTH_A"] == 72
        port = lambda p: (*([18, 18] if wide else [narrow(s[f"{kind}_WIDTH_{p}"]) for kind in ("READ", "WRITE")]), *(split(bits(s[f"{name}_{p}"], 36), s[f"READ_WIDTH_{p}"])[half] for name in ("INIT", "SRVAL")))
        result[f"RAMB18_Y{half}"] = half_ram(s, port("A"), port("B"), contents[half], wide)
        if wide:
            result[f"RAMB18_Y{half}"] |= {"SDP_READ_WIDTH_36", "SDP_WRITE_WIDTH_36"}
    return result | {"RAMB36": whole}


def fifo_rows(block, s):
    size, both, width = int(block[4:]), block.startswith("sync"), s["DATA_WIDTH"]
    register, wide, narrow = s.get("DO_REG", 1), width == 2 * size, 18 if width == 2 * size else width // 2 if size == 36 else width
    common = {"DOA_REG": register, "DOB_REG": register, "RSTREG_PRIORITY_A": "RSTREG", "RSTREG_PRIORITY_B": "RSTREG", "WRITE_MODE_A": "WRITE_FIRST", "WRITE_MODE_B": "WRITE_FIRST"}
    pins = {"CLKARDCLK": "RDCLK", "CLKBWRCLK": "WRCLK", "ENARDEN": "RDEN", "ENBWREN": "WREN", "RSTRAMARSTRAM": "RST"}
    common |= {f"IS_{pin}_INVERTED": s.get(f"IS_{own}_INVERTED", 0) for pin, own in pins.items()}
    # Without a net the register reset counts as inverted, except when it is unused in a synchronous FIFO.
    common["IS_RSTREGARSTREG_INVERTED"] = s.get("IS_RSTREG_INVERTED", 0) if both else 1
    common |= {f"IS_{pin}_INVERTED": 1 for pin in ("RSTRAMB", "RSTREGB")}
    parts = {}
    for name in ("INIT", "SRVAL"):
        word = bits(s.get(name, 0), 2 * size)
        if not wide:
            word[size:] = [word[0]] * (size // 18) + [0] * (size - size // 18)
        cut = (lambda w: split(w, width)) if size == 36 else (lambda w: [single(w, width)])
        low, high = cut(word[:size]), split(word[size:], 36) if size == 36 else [word[size:]]
        parts[name] = low, high
    rows = {}
    for half in range(size // 18):
        port = lambda n: ((narrow, 18 if wide else 1) if n == 0 else (18 if wide else 1, narrow)) + tuple(parts[name][n][half] for name in ("INIT", "SRVAL"))
        rows[f"RAMB18_Y{half}"] = half_ram(common, port(0), port(1), {"FIFO_MODE"} | ({"SDP_READ_WIDTH_36", "SDP_WRITE_WIDTH_36"} if wide else set()), True)
        if half:  # the enables and the memory reset act on the lower half only
            rows[f"RAMB18_Y{half}"] -= {"ZINV_ENARDEN", "ZINV_ENBWREN", "ZINV_RSTRAMARSTRAM"}
    empty = number(s["ALMOST_EMPTY_OFFSET"]) - (s.get("FIRST_WORD_FALL_THROUGH") == "TRUE")
    full = number(s["ALMOST_FULL_OFFSET"]) + (not both)
    rows[""] = {f"ZALMOST_{name}_OFFSET[{i}]" for name, value in (("EMPTY", empty), ("FULL", full)) for i, bit in enumerate(bits(value, 13)) if not bit}
    rows[""] |= ({"EN_SYN"} if both else set()) | ({"FIRST_WORD_FALL_THROUGH"} if s.get("FIRST_WORD_FALL_THROUGH") == "TRUE" else set())
    rows["RAMBFIFO36"] = {f"FIFO_DATA_WIDTH_CODE.{FIFO_CODES[size, width]}"} - {"FIFO_DATA_WIDTH_CODE.0"}
    if size == 36:
        rows["RAMB36"] = {"RAM_EXTENSION_A_NONE_OR_UPPER", "RAM_EXTENSION_B_NONE_OR_UPPER"} | {name for name in ("EN_ECC_READ", "EN_ECC_WRITE") if s.get(name) == "TRUE"}
        if width == 9:
            rows["RAMB36"] |= {f"BRAM36_{kind}_WIDTH_{p}_1" for kind in ("READ", "WRITE") for p in "AB"}
    return rows


def io_fifo_rows(block, s, index):
    name, default = (f"IN_FIFO_Y{index}", "ARRAY_MODE_4_X_8") if block == "in_fifo" else (f"OUT_FIFO_Y{index}", "ARRAY_MODE_8_X_4")
    result = {"IN_USE"} | ({default} if s["ARRAY_MODE"] == default else set()) | {f"{key}_2" for key in ("ALMOST_FULL_VALUE", "ALMOST_EMPTY_VALUE") if s[key] == 2}
    return {name: result | ({"OUTPUT_DISABLE"} if s.get("OUTPUT_DISABLE") == "TRUE" else set())}


class Blocks:
    def __init__(self, rows):
        self.rows = rows

    def table(self, tile, prefix):
        """{row: positions} of a tile below a prefix."""
        kind, result = self.rows.grid[tile]["type"], {}
        for block, table in self.rows.rows[kind].items():
            for name in table:
                if block not in self.rows.grid[tile]["bits"]:
                    continue
                head, _, rest = name.partition(".") if prefix else ("", "", name)
                if head == prefix and (prefix or "." not in name):
                    result[rest] = self.rows.positions(tile, name)
        return result

    def apply(self, tile, site, block, settings):
        """(positions that the settings of the block own, positions that they set, rows without a definition)"""
        s = FIXED.get(block, {}) | settings
        x, y = map(int, re.search(r"X(\d+)Y(\d+)", site).groups())
        if block.startswith("dsp"):
            area = self.rows.grid[tile]["bits"]["CLB_IO_CLK"]
            base, start = int(area["baseaddr"], 16), area["offset"] * 32
            place = lambda tokens: {(base + int(t.split("_")[0]), start + int(t.split("_")[1])) for t in tokens}
            owned, wanted = dsp_positions(s, y % 2)
            return place(owned), place(wanted), []
        if block in ("ram36", "wide36", "ram18"):
            groups = ram_rows(block, s)
        elif block.endswith("_fifo"):
            tile = next(name for name, value in self.rows.grid.items() if value["type"] == "CMT_COLUMN" and site in value["sites"])
            groups = io_fifo_rows(block, s, y % 4)
        elif block[:4] in ("fifo", "sync"):
            groups = fifo_rows(block, s)
        else:
            return set(), set(), []
        if "18" in block and y % 2:
            groups = {name.replace("RAMB18_Y0", "RAMB18_Y1"): value for name, value in groups.items()}
        owned, wanted, missing = set(), set(), []
        for prefix, names in groups.items():
            table = {name: at for name, at in self.table(tile, prefix).items() if prefix or re.match(r"Z?ALMOST|EN_SYN|FIRST_WORD", name)}
            for name, at in table.items():
                owned |= set(at)
            for name in names:
                if name not in table:
                    missing.append(f"{prefix}.{name}")
                else:
                    wanted |= {position for position, value in table[name].items() if value}
        return owned, wanted, missing


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("settings", type=Path)
    parser.add_argument("builds", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--variants", type=int, nargs="+", required=True)
    parser.add_argument("--assembler", type=Path)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    rows, part = Rows(args.repository, args.revision, args.openxc7), xc7target.part_yaml(args.openxc7)
    blocks, settings = Blocks(rows), json.loads(args.settings.read_text())
    args.output.mkdir(exist_ok=True)
    layout, owned_by, total = args.output / "layout.txt", {}, Counter()
    if args.assembler and not layout.exists():
        subprocess.run([sys.executable, Path(__file__).parents[1] / "openxc7/export-part-layout.py", part, layout], check=True)
    for variant in args.variants:
        folder = args.builds / str(variant)
        theirs = {(int(frame, 16), word * 32 + bit) for frame, word, bit in read_stream(args.openxc7, part, folder / "base.bit")}
        ours, notes = set(theirs), []
        for block, site, tile in (line.split("\t") for line in (folder / "cells.tsv").read_text().splitlines()):
            owned, wanted, missing = blocks.apply(tile, site, block, settings[variant][block])
            ours = ours - owned | wanted
            total[f"{block} positions"] += len(owned)
            extra, absent = wanted - theirs, (theirs & owned) - wanted
            total[f"{block} different"] += len(extra) + len(absent)
            name = lambda at: [f"{prefix}.{row}{'' if value else ' (0)'}" for prefix in ("RAMB18_Y0", "RAMB18_Y1", "RAMB36", "RAMBFIFO36", "") if tile.startswith("BRAM") for row, places in blocks.table(tile, prefix).items() for p, value in places.items() if p == at][:3]
            if extra or absent or missing:
                notes.append(f"  {block} {site}: only ours {[(hex(f), b, name((f, b))) for f, b in sorted(extra)][:4]}, only Vivado {[(hex(f), b, name((f, b))) for f, b in sorted(absent)][:4]}, no row {missing[:3]} ({len(extra)}, {len(absent)})")
        print(f"variant {variant}: {len(ours ^ theirs)} positions differ from Vivado")
        print("\n".join(notes)) if notes else None
        if args.assembler:
            table, stream = args.output / f"{variant}.tsv", args.output / f"{variant}.bin"
            table.write_text(ledger(ours))
            stream.unlink(missing_ok=True)
            subprocess.run([args.assembler, "assemble", "--crc", layout, table, stream], check=True)
            table.unlink()
    print(dict(total))


if __name__ == "__main__":
    main()
