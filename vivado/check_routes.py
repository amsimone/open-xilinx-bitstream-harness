#!/usr/bin/env python3
"""Compare the routed pips of Vivado designs with the pip rows of the database, in both directions (XC7_PART).

Every routed pip that has a row must have that row in the bitstream (a bidirectional pip: the row of one direction), and
every row that the bitstream matches in the interconnect tiles, where all rows are pips, must belong to a routed pip. A pip row is named TILE.DESTINATION.SOURCE, as Vivado writes SOURCE->>DESTINATION.

--bare is for the designs of force_routes.tcl, whose routes can end at a block that is not in use. At those block inputs only
the positions that select the source are compared. The others tell that the block is in use: an IDELAYCTRL or BUFR, or a clock
manager with external feedback. In the clock row tiles, --bare also reports every matching row that is not a routed pip.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
import re

from account_set_positions import tables
from field_supplement import borrow, extend
from slicem_wide_ram import json_text, read_stream
from verify_upstream_update import database
import xc7target

BLOCK_INPUT = re.compile(r"IDELAYCTRL_REFCLK$|RCLK_BEFORE_DIV\d$|(MMCM|PLLE2)_CLKFBIN$|MUX_OUT_FREQ_REF\d$")
CLOCK_ROWS = ("CLK_HROW_BOT_R", "CLK_HROW_TOP_R", "HCLK_CMT", "HCLK_CMT_L", "HCLK_L", "HCLK_R")
PIP = re.compile(r"\t(\w+)/[^\s.]*\.(\w+?)(<<)?-+>+(\w+)")


def pip_rows(rows):
    """Rows by tile type, keyed by (destination, source)."""
    result = {}
    for kind, blocks in rows.items():
        table = {tuple(name.split(".")[1:]): (wanted, clear) for name, wanted, clear in blocks.get("CLB_IO_CLK", ()) if name.count(".") == 2}
        result[kind] = table
    return result


def selecting(table):
    """The table with only the positions that differ between the sources of a block input."""
    result = dict(table)
    for target in {target for target, _ in table if BLOCK_INPUT.search(target)}:
        # The internal feedback of a clock manager has its own code, which no forced route uses.
        group = [pair for pair in table if pair[0] == target and "CLKFBOUT2IN" not in pair[1]]
        common = set.intersection(*(set(table[pair][0]) for pair in group))
        chosen = set().union(*(set(table[pair][0]) for pair in group)) - common
        for pair in group:
            wanted, clear = (set(part) for part in table[pair])
            result[pair] = tuple(sorted(wanted - common)), tuple(sorted(chosen - wanted if clear else ()))
    return result


def compare(grid, rows, bits, pips, bare=False, whole=None):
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
        # A row whose positions all belong to routed pips says nothing about a route of its own.
        covered = set().union(*(whole[kind][pair][0] for pair in used.get(tile, ()) if pair in table)) if bare else set()
        for pair, (wanted, clear) in table.items():
            match = matches(pair)
            # NAME.USED is not a pip: it marks a wire that drives a routed pip.
            routed = any(source == pair[0] for _, source in used.get(tile, ())) if pair[1] == "USED" else pair in used.get(tile, ())
            if routed:
                checked[kind] += 1
            if routed and not match and not ((tile, *pair) in reversible and matches(pair[::-1])):
                missing.append(f"{tile} {'.'.join(pair)}")
            elif match and not routed and wanted and (kind in ("INT_L", "INT_R") or bare and kind in CLOCK_ROWS and pair[0] != "ENABLE_BUFFER" and not set(wanted) <= covered):
                extra.append(f"{tile} {'.'.join(pair)}")
        without[kind] += len(used.get(tile, set()) - set(table))
    return missing, extra, checked, without


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("designs", type=Path, nargs="+")
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--bare", action="store_true", help="the designs come from force_routes.tcl")
    args = parser.parse_args()
    family, layout = xc7target.family(), xc7target.part_yaml(args.openxc7)
    grid = json.loads(database(args.repository, args.revision, f"{xc7target.fabric(args.openxc7)}/tilegrid.json", family))
    kinds = {t["type"] for t in grid.values()}
    rows = tables(args.repository, args.revision, kinds, family)
    if family != "artix7":
        borrow(rows, tables(args.repository, args.revision, kinds | {"MONITOR_BOT"}, "artix7"))
    extend(rows)
    rows, report, seen = pip_rows(rows), {}, Counter()
    whole = rows
    if args.bare:
        rows = {kind: selecting(table) for kind, table in rows.items()}
    for folder in args.designs:
        if not (folder / "reference.bit").exists():
            continue
        missing, extra, checked, without = compare(grid, rows, read_stream(args.openxc7, layout, folder / "reference.bit"), (folder / "reference-pips.tsv").read_text(), args.bare, whole)
        seen += checked
        report[folder.name] = {"checked": sum(checked.values()), "missing": sorted(missing), "extra": sorted(extra), "routed_without_row": sum(without.values())}
    print(json_text({"part": xc7target.PART, "checked_by_tile_type": dict(sorted(seen.items())), "designs": report}), end="")


if __name__ == "__main__":
    main()
