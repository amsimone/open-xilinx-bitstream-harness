#!/usr/bin/env python3
"""Compare candidate tile encodings and physical layout between 7-series parts."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import subprocess

from prjxray.db import Database

from part_layout import read_part_layout
from prjxray_corrections import digest


DEFAULT_TILES = ("INT_L", "INT_R", "CLBLL_L", "CLBLL_R", "CLBLM_L", "CLBLM_R", "BRAM_L", "BRAM_R", "DSP_L", "DSP_R")


def device(root, label):
    family, part = label.split(":", 1)
    directory = root / family
    layout = directory / part / "part.yaml"
    code, frames = read_part_layout(layout)
    grid = Database(directory, part).grid()
    instances = Counter(grid.gridinfo_at_tilename(name).tile_type for name in grid.tiles())
    pins = layout.with_name("package_pins.csv")
    metadata = {"part": part, "family": family, "idcode": f"{code:08x}", "frames": sum(count for _, count in frames),
                "part_layout_sha256": digest(layout), "package_pins_sha256": digest(pins) if pins.is_file() else None}
    return directory, metadata, frames, instances


def features(directory, tile):
    path = directory / f"segbits_{tile.lower()}.db"
    if not path.is_file():
        return {}, None
    rows = defaultdict(set)
    for line in path.read_text().splitlines():
        fields = line.partition("#")[0].split()
        if fields:
            name, *bits = fields
            rows[name].add(frozenset(bits))
    return rows, digest(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin", help="source family and part joined by a colon")
    parser.add_argument("target", nargs="+", help="target family and part joined by a colon")
    parser.add_argument("--tile", action="append", help="tile type to compare instead of the default core tile types")
    parser.add_argument("--database", type=Path, default=Path.home() / "openxc7/share/prjxray-db")
    args = parser.parse_args()
    labels = (args.origin, *args.target)
    if any(len(label.split(":")) != 2 or not all(label.split(":")) for label in labels):
        parser.error("supply each device as family:part")
    if len(set(args.target)) != len(args.target):
        parser.error("supply each target once")
    tiles = args.tile or DEFAULT_TILES
    original, origin, origin_frames, origin_instances = device(args.database, args.origin)
    templates = {tile: features(original, tile) for tile in tiles}
    results = []
    for label in args.target:
        directory, metadata, frames, instances = device(args.database, label)
        comparisons = {}
        for tile, (source, source_sha256) in templates.items():
            target, target_sha256 = features(directory, tile)
            common = source.keys() & target.keys()
            equal = sum(len(source[name]) == 1 and source[name] == target[name] for name in common)
            comparisons[tile] = {"origin_instances": origin_instances[tile], "target_instances": instances[tile],
                                 "origin_assignments": len(source), "target_assignments": len(target),
                                 "common_features": len(common), "equal_relative_assignments": equal,
                                 "origin_ambiguous_features": sum(len(values) > 1 for values in source.values()),
                                 "target_ambiguous_features": sum(len(values) > 1 for values in target.values()),
                                 "origin_segbits_sha256": source_sha256, "target_segbits_sha256": target_sha256}
        results.append({**metadata, "same_frame_ranges": origin_frames == frames,
                        "frame_count_ratio": metadata["frames"] / origin["frames"], "tile_types": comparisons})
    revision = subprocess.check_output(["git", "-C", args.database, "rev-parse", "HEAD"], text=True).strip()
    result = {"status": "candidate-portability-screen", "prjxray_db": revision, "origin": origin, "targets": results,
              "scope": "Pinned tile-relative assignments and target frame layouts"}
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
