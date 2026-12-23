#!/usr/bin/env python3
"""Count the database rows, supplement included, that Vivado designs of a part exercise (XC7_PART).

A row counts for its tile type once any tile of that type matches it. Rows without a set position cannot be counted.
This says which rows the designs reach. That a row means what its name says is the business of the other checks.

A multiplexer row (TILE.DESTINATION.SOURCE) that no design reaches counts as confirmed by structure if another destination
of the same kind uses the same code for all its sources, that destination was seen with this source, and every position of
the row was seen in other rows of its own destination.
"""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re

from account_set_positions import tables
from field_supplement import add_columns, borrow, extend
from slicem_wide_ram import json_text, read_stream
from verify_upstream_update import database
import xc7target


def confirmed_by_structure(features, seen):
    """Names of the unexercised multiplexer rows of one tile type that the exercised ones determine."""
    muxes, common = defaultdict(dict), defaultdict(set)
    for name, wanted, clear in features:
        parts = name.split(".")
        if len(parts) == 3 and wanted:
            muxes[parts[1]][parts[2]] = (name, frozenset(wanted), frozenset(clear))
            common[re.sub(r"\d+", "#", parts[1]), parts[2]].add(parts[1])
    codes, result = defaultdict(list), set()
    for target, sources in muxes.items():
        family = re.sub(r"\d+", "#", target)
        # A source that belongs to one destination only, such as its own cascade input, goes by its name without numbers.
        label = {source: source if len(common[family, source]) > 1 else re.sub(r"\d+", "#", source) for source in sources}
        uses = defaultdict(set)
        for source, (_, wanted, clear) in sources.items():
            for state, group in ((1, wanted), (0, clear)):
                for position in group:
                    uses[position].add((label[source], state))
        codes[family, len(label), len(set(label.values())), frozenset(map(frozenset, uses.values()))].append((target, label))
    for targets in codes.values():
        reached = {label[source] for target, label in targets for source, row in muxes[target].items() if row[0] in seen}
        for target, label in targets:
            positions = set().union(*(row[1] for row in muxes[target].values() if row[0] in seen))
            result |= {row[0] for source, row in muxes[target].items() if row[0] not in seen and label[source] in reached and row[1] <= positions}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("designs", type=Path, nargs="+")
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--list", action="store_true", help="also list the rows that neither count covers")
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
            structure = confirmed_by_structure(rows[kind][block], seen[kind, block])
            report[f"{kind} {block}"] = {"rows": len(names), "exercised": len(names & seen[kind, block]), "confirmed_by_structure": len(structure)}
            missing[f"{kind} {block}"] = sorted(names - seen[kind, block] - structure)
    total, reached, implied = (sum(v[key] for v in report.values()) for key in ("rows", "exercised", "confirmed_by_structure"))
    print(json_text({"part": xc7target.PART, "designs": count, "rows": total, "exercised": reached, "confirmed_by_structure": implied, "percent_exercised": round(100 * reached / total, 2), "percent_with_structure": round(100 * (reached + implied) / total, 2), "by_tile_type": report, **({"remaining": missing} if args.list else {})}), end="")


if __name__ == "__main__":
    main()
