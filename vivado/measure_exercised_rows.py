#!/usr/bin/env python3
"""Count the database rows, supplement included, that Vivado designs of a part exercise (XC7_PART).

A row counts for its tile type once any tile of that type matches it. Rows without a set position cannot be counted.
This says which rows the designs reach. That a row means what its name says is the business of the other checks.
"""

import argparse
from collections import defaultdict
import json
from pathlib import Path

from account_set_positions import tables
from field_supplement import add_columns, borrow, extend
from slicem_wide_ram import json_text, read_stream
from verify_upstream_update import database
import xc7target


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("designs", type=Path, nargs="+")
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--list", action="store_true", help="also list the rows that no design reaches")
    args = parser.parse_args()
    family, layout = xc7target.family(), xc7target.part_yaml(args.openxc7)
    grid = json.loads(database(args.repository, args.revision, f"{xc7target.fabric(args.openxc7)}/tilegrid.json", family))
    kinds = {t["type"] for t in grid.values()} | {a["alias"]["type"] for t in grid.values() for a in t["bits"].values() if "alias" in a}
    rows = tables(args.repository, args.revision, kinds, family)
    if family != "artix7":
        borrow(rows, tables(args.repository, args.revision, kinds | {"MONITOR_BOT"}, "artix7"))
    add_columns(grid)
    extend(rows)
    places, seen, count = defaultdict(set), defaultdict(set), 0
    for value in grid.values():
        for block, area in value["bits"].items():
            alias = area.get("alias")
            kind, shift = (alias["type"], alias["start_offset"] * 32) if alias else (value["type"], 0)
            places[kind, block].add((int(area["baseaddr"], 16), area["offset"] * 32 - shift))
    for folder in args.designs:
        if not (folder / "reference.bit").exists():
            continue
        count += 1
        have = {(int(frame, 16), word * 32 + bit) for frame, word, bit in read_stream(args.openxc7, layout, folder / "reference.bit")}
        for (kind, block), spots in places.items():
            left = [row for row in rows.get(kind, {}).get(block, ()) if row[1] and row[0] not in seen[kind, block]]
            for name, wanted, clear in left:
                (minor, bit), rest = wanted[0], wanted[1:]
                for base, start in spots:
                    if (base + minor, start + bit) in have and all((base + m, start + b) in have for m, b in rest) and not any((base + m, start + b) in have for m, b in clear):
                        seen[kind, block].add(name)
                        break
    report, missing = {}, {}
    for kind, block in sorted(places):
        names = {row[0] for row in rows.get(kind, {}).get(block, ()) if row[1]}
        if names:
            report[f"{kind} {block}"] = {"rows": len(names), "exercised": len(names & seen[kind, block])}
            missing[f"{kind} {block}"] = sorted(names - seen[kind, block])
    total, reached = (sum(v[key] for v in report.values()) for key in ("rows", "exercised"))
    print(json_text({"part": xc7target.PART, "designs": count, "rows": total, "exercised": reached, "percent": round(100 * reached / total, 2), "by_tile_type": report, **({"not_exercised": missing} if args.list else {})}), end="")


if __name__ == "__main__":
    main()
