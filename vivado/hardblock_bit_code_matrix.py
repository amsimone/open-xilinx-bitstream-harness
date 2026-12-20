#!/usr/bin/env python3
"""Write a coded attribute-bit sweep for hard blocks whose binary and hex attributes map bits one to one.

Every binary or hex attribute bit of the listed cells gets an index i. Case `set<k>` flips the bits whose code
(i + 1) has bit k set, and case `clear<k>` the bits whose code has it clear; `base` keeps the defaults. If a
frame position follows exactly one attribute bit, its changes over the set cases spell that bit's code and the
clear cases spell the complement, so 2 * ceil(log2(n + 1)) + 1 bitstreams map n bits. Positions that do not
decode consistently depend on more than one bit and need single-bit cases. A few random held-out cases check the
decoded map afterwards.

Input: `report_property -all` files of the cells (one per cell, named <cell>-properties.tsv).
Output: settings.tsv (case, cell, property, value) and bits.tsv (index, cell, property, bit, default bit).
"""

import argparse
import random
import re
from pathlib import Path

VALUE = re.compile(r"^(\d+)'([bh])([0-9a-fA-F_]+)$")


def attribute_bits(path, cell, skip, skip_pattern=None):
    bits = []
    for line in path.read_text().splitlines()[1:]:
        fields = line.split()
        if len(fields) < 4 or fields[1] not in ("binary", "hex") or fields[2] != "false" or fields[0] in skip \
                or (skip_pattern and re.fullmatch(skip_pattern, fields[0])):
            continue
        match = VALUE.match(fields[3])
        if not match:
            continue
        width, radix, digits = int(match.group(1)), match.group(2), match.group(3).replace("_", "")
        value = int(digits, 2 if radix == "b" else 16)
        bits += [(cell, fields[0], width, radix, bit, value >> bit & 1, value) for bit in range(width)]
    return bits


def render(width, radix, value):
    if radix == "b":
        return f"{width}'b{value:0{width}b}"
    return f"{width}'h{value:0{(width + 3) // 4}X}"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("output", type=Path)
    parser.add_argument("cells", nargs="+", help="cell names; reads <dir>/<cell>-properties.tsv")
    parser.add_argument("--properties-dir", type=Path, default=Path("."))
    parser.add_argument("--skip", action="append", default=[], help="attribute to leave at its default")
    parser.add_argument("--skip-pattern", help="regular expression for attributes to leave at their defaults")
    parser.add_argument("--properties-file", type=Path,
                        help="one report_property file for every cell, when all cells share their defaults")
    parser.add_argument("--heldout", type=int, default=4)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()

    bits = []
    for cell in args.cells:
        path = args.properties_file or args.properties_dir / f"{cell}-properties.tsv"
        bits += attribute_bits(path, cell, set(args.skip), args.skip_pattern)
    width = (len(bits) + 1).bit_length()
    rng = random.Random(args.seed)
    cases = {"base": set()}
    for k in range(width):
        cases[f"set{k}"] = {i for i in range(len(bits)) if (i + 1) >> k & 1}
        cases[f"clear{k}"] = {i for i in range(len(bits)) if not (i + 1) >> k & 1}
    for h in range(args.heldout):
        cases[f"heldout{h}"] = {i for i in range(len(bits)) if rng.random() < 0.5}

    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / "bits.tsv").open("w") as out:
        out.write("index\tcell\tproperty\tbit\tdefault\n")
        for i, (cell, prop, _, _, bit, default, _) in enumerate(bits):
            out.write(f"{i}\t{cell}\t{prop}\t{bit}\t{default}\n")
    attributes = {}
    for i, (cell, prop, width_, radix, bit, _, value) in enumerate(bits):
        attributes.setdefault((cell, prop), (width_, radix, value, []))[3].append((i, bit))
    with (args.output / "settings.tsv").open("w") as out:
        out.write("case\tcell\tproperty\tvalue\n")
        for case, flipped in cases.items():
            for (cell, prop), (width_, radix, value, members) in attributes.items():
                mask = sum(1 << bit for i, bit in members if i in flipped)
                if mask or case == "base":
                    out.write(f"{case}\t{cell}\t{prop}\t{render(width_, radix, value ^ mask)}\n")
    print(f"{len(bits)} attribute bits in {len(attributes)} attributes; {len(cases)} cases")


if __name__ == "__main__":
    main()
