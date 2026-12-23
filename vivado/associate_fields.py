#!/usr/bin/env python3
"""Find the settings behind set positions that no database row explains, from random designs of random_probe.tcl.

For each unexplained position, relative to its tile and grouped by the place of the site in the tile, this prints the
simplest combination of cell settings that holds wherever the position is set and nowhere else.
"""

import argparse
from collections import defaultdict
import itertools
import json
from pathlib import Path
import re

from account_set_positions import account, tables
from field_supplement import add_columns, extend
from slicem_wide_ram import read_stream
from verify_upstream_update import database
import xc7target


def site_place(tile, site):
    """Which of a tile's sites of this type this is, counted from the lowest."""
    kind = site.rsplit("_X", 1)[0]
    peers = sorted((s for s in tile["sites"] if s.rsplit("_X", 1)[0] == kind), key=lambda s: [int(n) for n in re.findall(r"\d+", s.rsplit("_X", 1)[1])])
    return f"{kind}.{peers.index(site)}"


def load(runs, repository, revision, openxc7, supplement=False):
    """Per design: the unexplained positions, and the listed cells by tile. The part comes from XC7_PART."""
    family, layout = xc7target.family(), xc7target.part_yaml(openxc7)
    grid = json.loads(database(repository, revision, f"{xc7target.fabric(openxc7)}/tilegrid.json", family))
    kinds = {t["type"] for t in grid.values()} | {a["alias"]["type"] for t in grid.values() for a in t["bits"].values() if "alias" in a}
    rows = tables(repository, revision, kinds, family)
    add_columns(grid)
    rows["CMT_COLUMN"] = {}
    if supplement:
        extend(rows)
    tile_of = {site: name for name, tile in grid.items() for site in tile["sites"]}
    for run in runs:
        if not (run / "reference.bit").exists():
            continue
        choices = json.loads((run / "choices.json").read_text())
        placed = {line.split("\t")[0]: line.split("\t")[2] for line in (run / "reference-cells.tsv").read_text().splitlines()}
        total, residual, _ = account(read_stream(openxc7, layout, run / "reference.bit"), grid, rows)
        cells = [(tile_of[placed[name]], placed[name], name, settings) for name, settings in choices.items() if placed.get(name) in tile_of]
        yield run.name, total, residual, cells, grid


def window(grid, tile, frame, bit):
    for block in grid[tile]["bits"].values():
        minor, offset = frame - int(block["baseaddr"], 16), bit - block["offset"] * 32
        if 0 <= minor < block["frames"] and 0 <= offset < block["words"] * 32:
            return minor, offset
    return None


def facts(settings):
    result = set()
    for key, value in settings.items():
        result.add(f"{key}={value}")
        if match := re.fullmatch(r"(\d+)'h([0-9a-f]+)", str(value)):
            result |= {f"{key}[{i}]={int(match[2], 16) >> i & 1}" for i in range(int(match[1]))}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("runs", type=Path, nargs="+")
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--show", type=int, default=2)
    parser.add_argument("--supplement", action="store_true", help="count the rows of field_supplement.py as known")
    args = parser.parse_args()
    seen, orphans = defaultdict(list), defaultdict(list)
    for name, total, residual, cells, grid in load(args.runs, args.repository, args.revision, args.openxc7, args.supplement):
        print(f"{name}: {total} set, {len(residual)} unexplained")
        claimed = set()
        for tile, site, cell, settings in cells:
            hits = {spot: key for key in residual if (spot := window(grid, tile, *key))}
            claimed |= set(hits.values())
            seen[settings["primitive"], site_place(grid[tile], site)].append((set(hits), facts(settings), f"{name}/{cell}@{site}"))
        for frame, bit in residual:
            if (frame, bit) not in claimed:
                owners = [f"{t}" for t in grid if window(grid, t, frame, bit)]
                orphans[f"{frame:08x}_{bit // 32}_{bit % 32}"].append((name, owners[:3]))
    for (primitive, place), entries in sorted(seen.items()):
        for spot in sorted(set().union(*(entry[0] for entry in entries))):
            hit, miss = [e for e in entries if spot in e[0]], [e for e in entries if spot not in e[0]]
            common = sorted(set.intersection(*(e[1] for e in hit)))
            best = []
            for size in (1, 2, 3):
                best = sorted((sum(set(combo) <= e[1] for e in miss), size, combo) for combo in itertools.combinations(common[:60], size))[:args.show]
                if best and best[0][0] == 0:
                    break
            print(f"{primitive} {place} {spot[0]}_{spot[1]}: {len(hit)} of {len(entries)}; " + (" | ".join(f"false {b[0]} {' & '.join(b[2])}" for b in best) or "no shared setting " + hit[0][2]))
    for key, found in sorted(orphans.items()):
        print("no cell", key, len(found), found[0])


if __name__ == "__main__":
    main()
