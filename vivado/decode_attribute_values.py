#!/usr/bin/env python3
"""Decode the bit code of every multi-valued attribute from a sweep of hardblock_bit_code_sweep.tcl that changes all of them at once.

Each position that changes between the cases must be a function of one attribute: either a bit of its value plus a constant, or
a table over its values. Positions that fit no attribute, or more than one, are reported.
"""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path

from slicem_wide_ram import json_text, read_stream
import xc7target


def number(value):
    try:
        return int(value)
    except ValueError:
        return value


def decode(run, openxc7, layout):
    settings, defaults = defaultdict(dict), {}
    for row in csv.DictReader((run / "settings.tsv").open(), delimiter="\t"):
        key = f"{row['cell']}.{row['property']}"
        if row["case"] == "base":
            defaults[key] = number(row["value"])
        else:
            settings[row["case"]][key] = number(row["value"])
    lost = set()
    for row in csv.DictReader((run / "rejected.tsv").open(), delimiter="\t"):
        if row["cell"] == "-":
            lost.add(row["case"])
        else:
            settings[row["case"]][f"{row['cell']}.{row['property']}"] = defaults[f"{row['cell']}.{row['property']}"]
    images = {"base": read_stream(openxc7, layout, run / "base.bit")}
    settings["base"] = dict(defaults)
    for case in settings:
        if case not in images and case not in lost:
            images[case] = read_stream(openxc7, layout, run / f"{case}.bit")
    cases = sorted(images)
    changing = set.union(*map(set, images.values())) - set.intersection(*map(set, images.values()))
    pattern = {p: tuple(p in images[c] for c in cases) for p in changing}
    owners = defaultdict(list)
    for key in defaults:
        values = [settings[c][key] for c in cases]
        whole = all(isinstance(v, int) for v in values)
        for position, seen in pattern.items():
            linear = next((f"value{'%+d' % offset if offset else ''} bit {bit}{' inverted' if invert else ''}" for offset in (0, -1, 1) for bit in range(12) for invert in (False, True)
                           if all((v + offset >> bit & 1 ^ invert) == s for v, s in zip(values, seen))), None) if whole else None
            table = {}
            if all(table.setdefault(v, s) == s for v, s in zip(values, seen)):
                # A table counts only if the values repeat often enough to prove it.
                if linear or len(cases) - len(table) >= 15:
                    owners[position].append((key, linear or sorted((v for v, s in table.items() if s), key=str), len(table)))
    return cases, defaults, pattern, owners, {key: sorted({settings[c][key] for c in cases}, key=str) for key in defaults}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    cases, defaults, pattern, owners, values = decode(args.run, args.openxc7, xc7target.part_yaml(args.openxc7))
    name = lambda p: f"{p[0]}_{p[1]:03d}_{p[2]:02d}"
    result = defaultdict(dict)
    for position, found in owners.items():
        if len(found) == 1:
            result[found[0][0]][name(position)] = found[0][1]
    print(json_text({"cases": len(cases), "attributes": {k: {"values": values[k], "positions": dict(sorted(result[k].items()))} for k in defaults if k in result},
                     "without_positions": sorted(k for k in defaults if k not in result), "ambiguous": {name(p): [f[0] for f in v] for p, v in owners.items() if len(v) > 1},
                     "unexplained": sorted(name(p) for p in pattern if p not in owners)}), end="")


if __name__ == "__main__":
    main()
