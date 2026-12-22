#!/usr/bin/env python3
"""Decode a sweep whose cases set every instance of a hard block alike, checking the change tile by tile.

For each case, the positions that differ from base.bit are grouped by tile. Within each tile type, every tile that
changes must change the same tile-relative positions, and in a type that hosts the swept instances every hosting
tile must change, so the pattern is the attribute's own. Attributes may share positions (a divide and a duty cycle
both write the high and low times), so positions are attributed to the cases that change them, not to one
attribute. Writes decoded.json in the form record_io_standard_sweep.py reads.
"""

import argparse
import csv
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from slicem_wide_ram import read_stream  # noqa: E402
import xc7target  # noqa: E402

PART = "xc7a35tcpg236-1"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run", type=Path)
    parser.add_argument("cells", type=Path, nargs="+", help="files of '<cell> <site>' lines for the instances")
    parser.add_argument("--toolchain", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    database = xc7target.database(args.toolchain)
    part = database / PART / "part.yaml"
    tilegrid = json.loads((database / "xc7a50t" / "tilegrid.json").read_text())
    site_tile = {site: name for name, tile in tilegrid.items() for site in tile.get("sites", {})}
    # Tiles are grouped by type and by which of their sites hold an instance (a BRAM tile may hold one or two).
    hosts = defaultdict(set)
    for path in args.cells:
        for line in path.read_text().splitlines():
            site = line.split()[1]
            tile = site_tile[site]
            # A single-pad I/O tile holds an even pad in one bank position and an odd one in another, so the row
            # parity is part of the key as well.
            hosts[tile].add((sorted(tilegrid[tile]["sites"]).index(site), int(re.search(r"Y(\d+)$", site)[1]) % 2))
    windows = []
    for name, tile in tilegrid.items():
        block = tile.get("bits", {}).get("CLB_IO_CLK")
        if block:
            windows.append((int(block["baseaddr"], 16), block["frames"], block["offset"], block["words"], name,
                            tile["type"]))

    def locate(frame, word):
        # Windows overlap (IOB and INT tiles share frames with I/O logic and DSP tiles): prefer a hosting tile.
        found = [(name not in hosts, name, kind, frame - first, word - offset)
                 for first, frames, offset, words, name, kind in windows
                 if first <= frame < first + frames and offset <= word < offset + words]
        return min(found)[1:] if found else None

    def image(case):
        return {(int(f, 16), w, b) for f, w, b in read_stream(args.toolchain, part, args.run / f"{case}.bit")}

    with (args.run / "settings.tsv").open() as source:
        cases = list(dict.fromkeys(row["case"] for row in csv.DictReader(source, delimiter="\t")))
    base = image("base")
    decoded, outside, checks = defaultdict(list), defaultdict(list), {}
    for case in cases:
        if case == "base" or not (args.run / f"{case}.bit").exists():
            continue
        delta = image(case) ^ base
        per_tile = defaultdict(set)
        for frame, word, bit in delta:
            key = f"{frame:08x}_{word:03d}_{bit:02d}"
            where = locate(frame, word)
            if where is None:
                outside[key].append(case)
                continue
            name, kind, rel_frame, rel_word = where
            per_tile[name].add((rel_frame, rel_word * 32 + bit))
            decoded[key].append(case)
        patterns = defaultdict(lambda: defaultdict(list))
        for name, pattern in per_tile.items():
            group = (tilegrid[name]["type"], tuple(sorted(hosts.get(name, ()))))
            patterns[group][frozenset(pattern)].append(name)
        problems = {}
        for group in set(patterns) | {(tilegrid[name]["type"], tuple(sorted(sites))) for name, sites in hosts.items()}:
            by_pattern = patterns.get(group, {})
            hosting = {name for name, sites in hosts.items()
                       if (tilegrid[name]["type"], tuple(sorted(sites))) == group}
            changed = {name for names in by_pattern.values() for name in names}
            if len(by_pattern) > 1 or (hosting and changed and changed != hosting):
                problems[f"{group[0]}/{group[1]}"] = {"patterns": len(by_pattern), "changed": len(changed),
                                                      "hosting": len(hosting)}
        checks[case] = {"changed": len(delta), "inconsistent_groups": problems,
                        "tile_types": sorted({kind for kind, _ in patterns})}
    report = {"cases": len(checks), "decoded_positions": len(decoded), "outside_windows": len(outside),
              "failed_cases": sorted(c for c, v in checks.items() if v["inconsistent_groups"]),
              "checks": checks, "decoded": {k: sorted(v) for k, v in sorted(decoded.items())},
              "outside": {k: sorted(v) for k, v in sorted(outside.items())}}
    (args.run / "decoded.json").write_text(json.dumps(report, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: report[k] for k in ("cases", "decoded_positions", "outside_windows", "failed_cases")}))


if __name__ == "__main__":
    main()
