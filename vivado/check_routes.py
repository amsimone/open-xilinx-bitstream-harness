#!/usr/bin/env python3
"""Compare the routed pips of Vivado designs with the pip rows of the database, in both directions (XC7_PART).

Every routed pip that has a row must have that row in the bitstream (a bidirectional pip: the row of one direction), and
every row that the bitstream matches in the interconnect tiles, where all rows are pips, must belong to a routed pip. A pip row is named TILE.DESTINATION.SOURCE, as Vivado writes SOURCE->>DESTINATION.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
import re

from account_set_positions import tables
from field_supplement import borrow
from slicem_wide_ram import json_text, read_stream
from verify_upstream_update import database
import xc7target

PIP = re.compile(r"\t(\w+)/[^\s.]*\.(\w+?)(<<)?-+>+(\w+)")


def pip_rows(rows):
    """Rows by tile type, keyed by (destination, source)."""
    result = {}
    for kind, blocks in rows.items():
        table = {tuple(name.split(".")[1:]): (wanted, clear) for name, wanted, clear in blocks.get("CLB_IO_CLK", ()) if name.count(".") == 2}
        result[kind] = table
    return result


def compare(grid, rows, bits, pips):
    have = {(int(frame, 16), word * 32 + bit) for frame, word, bit in bits}
    used, reversible = {}, set()
    for match in PIP.finditer(pips):
        tile, source, both, target = match.groups()
        used.setdefault(tile, set()).add((target, source))
        if both:
            used[tile].add((source, target))
            reversible |= {(tile, target, source), (tile, source, target)}
    missing, extra, checked, without = [], [], Counter(), Counter()
    for tile, value in grid.items():
        area = value["bits"].get("CLB_IO_CLK")
        alias = area.get("alias") if area else None
        kind = alias["type"] if alias else value["type"]
        table = rows.get(kind, {})
        if not area or alias or not table:
            continue
        base, start = int(area["baseaddr"], 16), area["offset"] * 32
        matches = lambda pair: pair in table and all((base + m, start + b) in have for m, b in table[pair][0]) and not any((base + m, start + b) in have for m, b in table[pair][1])
        for pair, (wanted, clear) in table.items():
            match = matches(pair)
            routed = pair in used.get(tile, ())
            if routed:
                checked[kind] += 1
            if routed and not match and not ((tile, *pair) in reversible and matches(pair[::-1])):
                missing.append(f"{tile} {'.'.join(pair)}")
            elif match and not routed and wanted and kind in ("INT_L", "INT_R"):
                extra.append(f"{tile} {'.'.join(pair)}")
        without[kind] += len(used.get(tile, set()) - set(table))
    return missing, extra, checked, without


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("designs", type=Path, nargs="+")
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    family, layout = xc7target.family(), xc7target.part_yaml(args.openxc7)
    grid = json.loads(database(args.repository, args.revision, f"{xc7target.fabric(args.openxc7)}/tilegrid.json", family))
    kinds = {t["type"] for t in grid.values()}
    rows = tables(args.repository, args.revision, kinds, family)
    if family != "artix7":
        borrow(rows, tables(args.repository, args.revision, kinds | {"MONITOR_BOT"}, "artix7"))
    rows, report, seen = pip_rows(rows), {}, Counter()
    for folder in args.designs:
        if not (folder / "reference.bit").exists():
            continue
        missing, extra, checked, _ = compare(grid, rows, read_stream(args.openxc7, layout, folder / "reference.bit"), (folder / "reference-pips.tsv").read_text())
        seen += checked
        report[folder.name] = {"checked": sum(checked.values()), "missing": sorted(missing), "extra": sorted(extra)}
    print(json_text({"part": xc7target.PART, "checked_by_tile_type": dict(sorted(seen.items())), "designs": report}), end="")


if __name__ == "__main__":
    main()
