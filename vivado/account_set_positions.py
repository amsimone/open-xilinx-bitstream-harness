#!/usr/bin/env python3
"""List every set frame position of Vivado bitstreams that no fully matching database row explains.

A row explains its set tokens only if all its tokens, signs included, agree with the frames. Results are grouped by
tile type and by position within the tile. A residual is a missing position, a wrong row or an unknown feature.
"""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import subprocess

from slicem_wide_ram import digest, json_text, read_stream
from verify_upstream_update import database
import xc7target


def tables(repository, revision, kinds, family="artix7"):
    result = {}
    files = set(subprocess.check_output(["git", "-C", repository, "ls-tree", "--name-only", revision, f"{family}/"], text=True).split())
    for kind in kinds:
        by_block = defaultdict(list)
        for block, suffix in (("CLB_IO_CLK", ""), ("BLOCK_RAM", ".block_ram")):
            name = f"segbits_{kind.lower()}{suffix}.db"
            if f"{family}/{name}" not in files:
                continue
            text = database(repository, revision, name, family)
            for line in text.splitlines():
                name, *tokens = line.split()
                parsed = [(token[0] != "!", *map(int, token.lstrip("!").split("_"))) for token in tokens if "_" in token]
                if parsed:
                    by_block[block].append((name, [t[1:] for t in parsed if t[0]], [t[1:] for t in parsed if not t[0]]))
        result[kind] = by_block
    return result


def account(bits, grid, rows):
    """Return residual coordinates, and the tiles whose window holds each of them."""
    frames = defaultdict(set)
    for frame, word, bit in bits:
        frames[int(frame, 16)].add(word * 32 + bit)
    explained, windows = defaultdict(set), []
    for name, tile in grid.items():
        for block, area in tile["bits"].items():
            first, offset, count, words = int(area["baseaddr"], 16), area["offset"] * 32, area["frames"], area["words"]
            have = {(minor, position - offset) for minor in range(count) for position in frames.get(first + minor, ())
                    if offset <= position < offset + 32 * words}
            if not have:
                continue
            windows.append((name, tile["type"], block, first, offset, have))
            source = area.get("alias")
            kind, shift = (source["type"], source["start_offset"] * 32) if source else (tile["type"], 0)
            for _, wanted, clear in rows[kind].get(block, ()):
                if wanted and all((m, b - shift) in have for m, b in wanted) and not any((m, b - shift) in have for m, b in clear):
                    for m, b in wanted:
                        explained[first + m].add(b - shift + offset)
    residual = {(frame, position) for frame, positions in frames.items() for position in positions - explained[frame]}
    owners = defaultdict(list)
    for name, kind, block, first, offset, have in windows:
        for minor, position in have:
            if (first + minor, position + offset) in residual:
                owners[first + minor, position + offset].append((name, kind, block, minor, position))
    return len(bits), residual, owners


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("bitstreams", type=Path, nargs="+")
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    grid = json.loads(database(args.repository, args.revision, "xc7a50t/tilegrid.json"))
    kinds = {tile["type"] for tile in grid.values()} | {area["alias"]["type"] for tile in grid.values() for area in tile["bits"].values() if "alias" in area}
    rows, layout = tables(args.repository, args.revision, kinds), xc7target.part_yaml(args.openxc7)
    groups, files, outside = defaultdict(lambda: {"count": 0, "files": set(), "examples": set()}), {}, Counter()
    for path in args.bitstreams:
        total, residual, owners = account(read_stream(args.openxc7, layout, path), grid, rows)
        files[str(path)] = {"set": total, "unexplained": len(residual), "sha256": digest(path)}
        for key in residual:
            if key not in owners:
                outside[f"{key[0]:08x}_{key[1] // 32:03d}_{key[1] % 32:02d}"] += 1
            for name, kind, block, minor, position in owners.get(key, ()):
                group = groups[f"{kind}/{block}/{minor}_{position}"]
                group["count"] += 1
                group["files"].add(str(path))
                if len(group["examples"]) < 4:
                    group["examples"].add(name)
    print(json_text({"database_revision": args.revision, "files": files, "outside_tile_windows": dict(outside),
                     "unexplained": {key: {"count": value["count"], "files": len(value["files"]), "examples": sorted(value["examples"])}
                                     for key, value in sorted(groups.items())}}), end="")


if __name__ == "__main__":
    main()
