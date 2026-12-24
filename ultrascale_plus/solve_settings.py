#!/usr/bin/env python3
"""Find the positions of block settings from designs of generate_block_design.py:
<grid.json> <layout.json> <primitive> <rows.json> <design folder> ...

Every cell of the primitive is one sample: its settings, and the bits of its tile. Cells are kept apart by the place of their
site in the tile. A position belongs to a setting when the setting alone decides its value in all samples, and to a pair of
settings when it takes both. Every value of the setting must occur at least twice. Positions that change without such a rule are listed as open.
"""

from collections import Counter, defaultdict
from itertools import combinations
import json
from pathlib import Path
import re
import sys

import numpy

from check_rows import Design, number
from frames import addresses_of


def written_cells(folder):
    """{cell: (primitive, {setting: value}, {pin: net})} as design.v has them."""
    result = {}
    for module in re.split(r"(?m)^module ", (folder / "design.v").read_text())[1:]:
        prefix = f"g{match[1]}/" if (match := re.match(r"group(\d+) ", module)) else ""
        for kind, values, name, pins in re.findall(r"\(\* DONT_TOUCH = \"TRUE\" \*\) (\w+) #\((.*?)\) (c\d+) \((.*)\);", module):
            result[prefix + name] = (kind, dict(re.findall(r"\.(\w+)\(([^)]*)\)", values)), dict(re.findall(r"\.(\w+)\(([^)]*)\)", pins)))
    return result


def settings_of(folder, primitive):
    """{cell: {setting: value}}. Wide values are split into bits."""
    result = {}
    exported = {}
    for line in (folder / "cells.tsv").read_text().splitlines():
        cell, kind, bel, site, tile, *values = line.split("\t")
        if kind == primitive:
            exported[cell] = (site, tile, dict(value.split("=", 1) for value in values))
    written = {name: values for name, (kind, values, _) in written_cells(folder).items() if kind == primitive}
    for cell, (site, tile, values) in exported.items():
        settings = {}
        for key, value in (written.get(cell, {}) | {key: value for key, value in values.items() if value != ""}).items():
            value = value.strip('"')
            if match := re.match(r"(\d+)'[hb]", value):
                if re.match(r"INITP?_[0-9A-F]{2}$", key):
                    continue
                width, code = int(match[1]), number(value)
                settings |= {f"{key}[{i}]" if width > 1 else key: code >> i & 1 for i in range(width)}
            elif cell not in written or key in written[cell]:
                settings[key] = value
        result[cell] = (site, tile, settings)
    return result


def solve(samples, bits):
    """Rules for the columns of bits: {position: (settings, {values: bit})}, and the positions without one."""
    names = sorted({name for settings in samples for name in settings})
    columns = {}
    for name in names:
        values = [settings.get(name) for settings in samples]
        kinds = {value: at for at, value in enumerate(sorted(set(values), key=str))}
        if 1 < len(kinds) <= 40 and min(Counter(values).values()) >= 2:
            columns[name] = (numpy.array([kinds[value] for value in values]), list(kinds))
    rules, open_positions = {}, []
    changing = [at for at in range(bits.shape[1]) if bits[:, at].any() and not bits[:, at].all()]
    fits = lambda codes, size, column: all(low in (0, count) for low, count in zip(numpy.bincount(codes, column, size), numpy.bincount(codes, minlength=size)))
    for at in changing:
        column = bits[:, at]
        single = [name for name, (codes, kinds) in columns.items() if fits(codes, len(kinds), column)]
        if single:
            rules[at] = single
            continue
        pairs = []
        for a, b in combinations(columns, 2):
            (x, p), (y, q) = columns[a], columns[b]
            if fits(x * len(q) + y, len(p) * len(q), column):
                pairs.append((a, b))
        if pairs:
            rules[at] = pairs
        else:
            open_positions.append(at)
    return columns, rules, open_positions


def main():
    grid, layout, primitive, output, *folders = sys.argv[1:]
    grid, addresses = json.loads(Path(grid).read_text()), addresses_of(layout)
    samples = defaultdict(list)
    for folder in map(Path, folders):
        design = Design(folder, grid, addresses)
        for site, tile, settings in settings_of(folder, primitive).values():
            place = sorted(grid[tile]["sites"], key=lambda name: [int(x) for x in re.findall(r"\d+", name)])
            place = [name for name in place if name.split("_")[0] == site.split("_")[0]].index(site)
            samples[grid[tile]["type"], place].append((settings, design.window(tile, "CLB_IO_CLK")))
    result = {}
    for (kind, place), items in sorted(samples.items()):
        frames, height = items[0][1].shape
        columns, rules, unknown = solve([settings for settings, _ in items], numpy.array([window.reshape(-1) for _, window in items]))
        name = lambda at: f"{at // height:02d}_{at % height:02d}"
        found = defaultdict(dict)
        bits = numpy.array([window.reshape(-1) for _, window in items])
        for at, choices in rules.items():
            for choice in choices[:3]:
                keys = (choice,) if isinstance(choice, str) else choice
                codes = [tuple(columns[key][1][columns[key][0][i]] for key in keys) for i in range(len(items))]
                ones = sorted({"&".join(map(str, code)) for code, bit in zip(codes, bits[:, at]) if bit})
                found[" & ".join(keys)][name(at)] = ones
        known = {key for choices in rules.values() for choice in choices for key in ((choice,) if isinstance(choice, str) else choice)}
        result[f"{kind} {place}"] = {"samples": len(items), "rules": found, "open": [name(at) for at in unknown], "settings_without_position": sorted(set(columns) - known),
                                     "always_set": [name(int(at)) for at in numpy.nonzero(bits.all(0))[0]]}
        print(kind, place, len(items), "samples,", len(rules), "positions with a rule,", len(unknown), "open,", "no position:", sorted(set(columns) - known)[:30])
    Path(output).write_text(json.dumps(result, indent=1) + "\n")


if __name__ == "__main__":
    main()
