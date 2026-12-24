#!/usr/bin/env python3
"""Explain the routed pips of Vivado designs that have no row of their own name (XC7_PART).

Such a pip needs no row if it is the only way into its wire. If the wire has several sources, some positions must tell them
apart. For each pair of sources of such a wire this looks for a position of a known row that every tile with one source sets
and no tile with the other does. The row must share a word with the wires, or the match counts as doubtful. <sources> lists "tile_type destination source is_pseudo" for all pips into these wires, as
list_pips.tcl writes them. Only pips without a row are looked at, whether or not the database calls them fixed. A pair without such a position is reported, unless too few tiles were seen.
"""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

from account_set_positions import tables
from check_routes import PIP
from field_supplement import add_columns, borrow, extend
from slicem_wide_ram import json_text, read_stream
from verify_upstream_update import database
import xc7target


def words(name):
    return {word for word in re.findall(r"[A-Z]{3,}", name.replace("GCLK", "CLK")) if word not in ("CMT", "IOI", "DSP", "FIFO", "TOP", "LEAF")}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("sources", type=Path)
    parser.add_argument("designs", type=Path, nargs="+")
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    family, layout = xc7target.family(), xc7target.part_yaml(args.openxc7)
    grid = json.loads(database(args.repository, args.revision, f"{xc7target.fabric(args.openxc7)}/tilegrid.json", family))
    kinds = {t["type"] for t in grid.values()} | {a["alias"]["type"] for t in grid.values() for a in t["bits"].values() if "alias" in a}
    rows = tables(args.repository, args.revision, kinds, family)
    if family != "artix7":
        borrow(rows, tables(args.repository, args.revision, kinds | {"MONITOR_BOT"}, "artix7"))
    add_columns(grid)
    extend(rows)
    owners = defaultdict(lambda: defaultdict(set))
    for kind, blocks in rows.items():
        for name, wanted, _ in blocks.get("CLB_IO_CLK", ()):
            for position in wanted:
                owners[kind][position].add(name.split(".", 1)[1])
    regions = {tile["bits"]["CLB_IO_CLK"]["baseaddr"]: name for name, tile in grid.items() if name.startswith("CMT_COLUMN_")}
    columns = {}
    for name, tile in grid.items():
        if name.startswith("CMT_TOP_") and tile["bits"]:
            columns[re.search(r"_X(\d+)Y", name)[1], tile["clock_region"]] = regions[tile["bits"]["CLB_IO_CLK"]["baseaddr"]]
    sources = defaultdict(set)
    for line in args.sources.read_text().splitlines():
        kind, target, source, _ = line.split()
        sources[kind, target].add(source)
    named = {(kind, *name.split(".")[1:]) for kind, blocks in rows.items() for block in blocks.values() for name, _, _ in block if name.count(".") == 2}
    seen, single, unknown, bare = defaultdict(lambda: [None, set(), 0]), set(), set(), set()
    for folder in args.designs:
        if not (folder / "reference.bit").exists():
            continue
        have = defaultdict(set)
        for frame, word, bit in read_stream(args.openxc7, layout, folder / "reference.bit"):
            have[int(frame, 16)].add(word * 32 + bit)
        routed, cache = set(PIP.findall((folder / "reference-pips.tsv").read_text())), {}
        for tile, source, _, target in routed:
            kind = grid[tile]["type"]
            if (kind, target) not in sources:
                unknown.add(f"{kind} {target} {source}")
                continue
            if all((kind, target, other) in named or (kind, other, target) in named for other in sources[kind, target]):
                continue
            if len(sources[kind, target]) < 2:
                single.add((kind, target))
                continue
            place = tile
            if kind.startswith("CMT_"):
                x = int(re.search(r"_X(\d+)Y", tile)[1])
                place = next(columns[str(x + step), grid[tile]["clock_region"]] for step in (0, -1, 1) if (str(x + step), grid[tile]["clock_region"]) in columns)
            area = grid[place]["bits"].get("CLB_IO_CLK")
            if not area:
                bare.add(f"{kind} {target} {source}")
                continue
            alias = area.get("alias")
            table = alias["type"] if alias else grid[place]["type"]
            if place not in cache:
                base, start = int(area["baseaddr"], 16), (area["offset"] - (alias["start_offset"] if alias else 0)) * 32
                cache[place] = {(minor, bit) for minor, bit in owners[table] if start + bit in have[base + minor]}
            entry = seen[kind, target, source, table + (f"/{alias['start_offset']}" if alias else "") + ("@" + str(int(re.search(r"Y(\d+)$", tile)[1]) % 52) if kind.startswith("CMT_") else "")]
            entry[0] = set(cache[place]) if entry[0] is None else entry[0] & cache[place]
            entry[1] |= cache[place]
            entry[2] += 1
    wires, report, unresolved, few, doubtful = defaultdict(dict), {}, [], [], {}
    for (kind, target, source, table), entry in seen.items():
        wires[kind, target, table][source] = entry
    for (kind, target, table), found in sorted(wires.items()):
        for one in sorted(found):
            for other in sorted(found):
                if one >= other:
                    continue
                apart = found[one][0] - found[other][1] | found[other][0] - found[one][1]
                name = f"{kind} {target}: {one} ({found[one][2]}) or {other} ({found[other][2]})"
                if apart:
                    names = sorted({owner for position in apart for owner in owners[re.split("[/@]", table)[0]][position]})
                    related = [owner for owner in names if words(owner) & words(f"{target} {one} {other}")]
                    (report if related else doubtful)[name] = (related or names)[:4]
                else:
                    (few if min(found[one][2], found[other][2]) < 4 else unresolved).append(name)
    print(json_text({"part": xc7target.PART, "wires_with_one_source": len(single), "pips_not_listed": sorted(unknown), "tiles_without_configuration": sorted(bare), "pairs_told_apart": len(report), "told_apart_by_unrelated_rows": doubtful, "not_told_apart": unresolved, "not_told_apart_in_few_tiles": few, "rows_that_tell_apart": report}), end="")


if __name__ == "__main__":
    main()
