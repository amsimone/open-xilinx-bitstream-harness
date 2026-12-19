#!/usr/bin/env python3
"""Decode a hardblock_bit_code_sweep.tcl run into a map from frame positions to attribute bits.

Each case's flipped attribute bits are read from settings.tsv, less the settings Vivado rejected (rejected.tsv).
A position decodes to attribute bit j when, over all coded cases, it changes from the base image exactly in the
cases that flip j. The held-out cases are then predicted from the decoded map alone, as the XOR of the base
image and every decoded position whose bit the case flips, and must match the observed frames exactly within
the decoded positions. Positions that change but match no single bit are listed as unresolved.

Writes decoded.json: {position: [cell, property, bit, default]}, the held-out comparison and the unresolved
positions.
"""

import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from slicem_wide_ram import read_stream  # noqa: E402
import xc7target  # noqa: E402

PART = "xc7a35tcpg236-1"


def name(coord):
    frame, word, bit = coord
    return f"{frame}_{word:03d}_{bit:02d}"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run", type=Path)
    parser.add_argument("--toolchain", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    run = args.run
    part = xc7target.database(args.toolchain) / PART / "part.yaml"

    with (run / "bits.tsv").open() as source:
        bits = list(csv.DictReader(source, delimiter="\t"))
    index = {(b["cell"], b["property"], int(b["bit"])): int(b["index"]) for b in bits}
    defaults = {}
    flipped = {}
    with (run / "settings.tsv").open() as source:
        rows = list(csv.DictReader(source, delimiter="\t"))
    for row in rows:
        if row["case"] == "base":
            defaults[row["cell"], row["property"]] = row["value"]
    rejected = set()
    if (run / "rejected.tsv").exists():
        with (run / "rejected.tsv").open() as source:
            for row in csv.DictReader(source, delimiter="\t"):
                rejected.add((row["case"], row["cell"], row["property"]))

    def value_of(text):
        width, rest = text.split("'")
        return int(rest[1:], 2 if rest[0] == "b" else 16)

    for row in rows:
        case = row["case"]
        flipped.setdefault(case, set())
        if case == "base" or (case, row["cell"], row["property"]) in rejected:
            continue
        mask = value_of(row["value"]) ^ value_of(defaults[row["cell"], row["property"]])
        bit = 0
        while mask:
            if mask & 1:
                flipped[case].add(index[row["cell"], row["property"], bit])
            mask >>= 1
            bit += 1
    whole_case_failures = {case for case, cell, _ in rejected if cell == "-"}

    images = {}
    for case in flipped:
        path = run / f"{case}.bit"
        if case in whole_case_failures or not path.exists():
            continue
        images[case] = set(map(name, read_stream(args.toolchain, part, path)))
    base = images["base"]
    coded = sorted(c for c in images if c.startswith(("set", "clear")))
    heldout = sorted(c for c in images if c.startswith("heldout"))
    signature = {}
    for i in range(len(bits)):
        key = tuple(i in flipped[c] for c in coded)
        signature.setdefault(key, []).append(i)
    changed = set()
    for c in coded:
        changed |= images[c] ^ base
    decoded, unresolved = {}, []
    for position in sorted(changed):
        key = tuple(position in (images[c] ^ base) for c in coded)
        match = signature.get(key, [])
        if len(match) == 1:
            b = bits[match[0]]
            decoded[position] = [b["cell"], b["property"], int(b["bit"]), int(b["default"]),
                                 int(position in base)]
        else:
            unresolved.append(position)
    checks = {}
    for c in heldout:
        predicted = set(base)
        for position, (cell, prop, bit, _, _) in decoded.items():
            if index[cell, prop, bit] in flipped[c]:
                predicted ^= {position}
        scope = set(decoded)
        diff = sorted((predicted ^ images[c]) & scope)
        checks[c] = {"flipped_bits": len(flipped[c]), "mismatches_in_decoded_positions": diff,
                     "changes_outside_decoded_positions": len((images[c] ^ base) - scope)}
    by_attribute = {}
    for position, (cell, prop, bit, _, _) in decoded.items():
        by_attribute.setdefault(f"{cell}.{prop}", set()).add(bit)
    report = {
        "coded_cases": coded,
        "heldout": checks,
        "decoded_positions": len(decoded),
        "attribute_bits_with_a_position": len({(c, p, b) for c, p, b, _, _ in decoded.values()}),
        "attribute_bits": len(bits),
        "rejected_settings": len(rejected),
        "unresolved_positions": unresolved,
        "decoded": decoded,
    }
    (run / "decoded.json").write_text(json.dumps(report, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k not in ("decoded", "unresolved_positions")}
                     | {"unresolved": len(unresolved)}, indent=1))


if __name__ == "__main__":
    main()
