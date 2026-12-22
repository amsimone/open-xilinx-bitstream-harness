#!/usr/bin/env python3
"""Compare two Vivado images of designs that use every site of some tile types in two ways.

Only positions inside the windows of the given tile types count, and with --named-only only those that
Project X-Ray names for the type (DSP windows overlap the INT tiles of their column, whose routing differs between
two placements). Every tile of a type must change the same
tile-relative positions, or the comparison fails; with --cells, tiles are instead grouped by type and by which of
their sites hold an instance, and a tile holding none must not change. Changed positions are matched against Project X-Ray's segbits
for the tile type, reporting each feature named and any position X-Ray does not name. Writes a JSON report.
"""

import argparse
import collections
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from slicem_wide_ram import read_stream  # noqa: E402
import xc7target  # noqa: E402

PART = "xc7a35tcpg236-1"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base", type=Path)
    parser.add_argument("variant", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--types", nargs="+", required=True)
    parser.add_argument("--named-only", action="store_true")
    parser.add_argument("--feature", help="with --named-only, only positions of X-Ray features matching this regex")
    parser.add_argument("--cells", type=Path, nargs="+", help="files of '<cell> <site>' lines for the instances")
    parser.add_argument("--toolchain", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    database = xc7target.database(args.toolchain)
    part = database / PART / "part.yaml"
    tilegrid = json.loads((database / "xc7a50t" / "tilegrid.json").read_text())

    def image(path):
        return {(int(f, 16), w, b) for f, w, b in read_stream(args.toolchain, part, path)}

    delta = image(args.base) ^ image(args.variant)
    base_image = image(args.base)
    named = collections.defaultdict(set)
    for kind in args.types:
        path = database / f"segbits_{kind.lower()}.db"
        for line in path.read_text().splitlines() if path.exists() else ():
            if args.feature and not re.search(args.feature, line.split()[0]):
                continue
            for bit in line.split()[1:]:
                frame, offset = map(int, bit.lstrip("!").split("_"))
                named[kind].add((frame, offset))
    hosted = collections.defaultdict(set)
    for path in args.cells or ():
        site_tile = {site: name for name, tile in tilegrid.items() for site in tile.get("sites", {})}
        for line in path.read_text().splitlines():
            site = line.split()[1]
            hosted[site_tile[site]].add(sorted(tilegrid[site_tile[site]]["sites"]).index(site))
    by_frame = collections.defaultdict(list)
    for frame, word, bit in delta:
        by_frame[frame].append((word, bit))
    per_type = collections.defaultdict(lambda: collections.defaultdict(list))
    positions = {}
    for name, tile in tilegrid.items():
        if tile["type"] not in args.types:
            continue
        block = tile["bits"]["CLB_IO_CLK"]
        first, offset = int(block["baseaddr"], 16), block["offset"]
        relative = frozenset((frame - first, (word - offset) * 32 + bit)
                             for frame in range(first, first + block["frames"]) for word, bit in by_frame.get(frame, ())
                             if offset <= word < offset + block["words"]
                             and (not args.named_only
                                  or (frame - first, (word - offset) * 32 + bit) in named[tile["type"]]))
        group = tile["type"] if args.cells is None else f"{tile['type']}/{','.join(map(str, sorted(hosted[name])))}"
        per_type[group][relative].append(name)
        for frame, bit in relative:
            position = (first + frame, offset + bit // 32, bit % 32)
            positions[f"{position[0]:08x}_{position[1]:03d}_{position[2]:02d}"] = {
                "tile": name, "relative": f"{frame}_{bit}", "set_in_base": position in base_image}
    consistent = all(len(patterns) == 1 for patterns in per_type.values())
    if args.cells is not None:
        consistent = consistent and all(not next(iter(patterns)) for group, patterns in per_type.items()
                                        if group.endswith("/"))
    names = {}
    for group, patterns in per_type.items():
        kind = group.split("/")[0]
        segbits = collections.defaultdict(list)
        path = database / f"segbits_{kind.lower()}.db"
        if path.exists():
            for line in path.read_text().splitlines():
                feature, *bits = line.split()
                for bit in bits:
                    if not bit.startswith("!"):
                        segbits[bit].append(feature)
        pattern = next(iter(patterns))
        names[group] = {f"{frame:02d}_{bit:02d}": segbits.get(f"{frame:02d}_{bit:02d}", [])
                       for frame, bit in sorted(pattern)}
    report = {"consistent": consistent, "types": {kind: {"patterns": len(p), "tiles": sum(map(len, p.values()))}
                                                  for kind, p in per_type.items()},
              "positions": len(positions), "xray_names": names, "decoded": positions}
    args.output.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n")
    unnamed = sum(1 for kind in names.values() for features in kind.values() if not features)
    print(json.dumps({"consistent": consistent, "types": report["types"], "positions": len(positions),
                      "relative_positions_without_xray_name": unnamed}))


if __name__ == "__main__":
    main()
