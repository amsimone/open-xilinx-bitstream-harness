#!/usr/bin/env python3
"""Decode an io_standard_sweep.tcl run: which frame positions each I/O setting changes, checked tile by tile.

Each case applies the same settings to every port, so every I/O tile whose pads are used in the same way must
change the same tile-relative positions. Tiles are grouped by type and by which of their pads the design uses
(from the base image's placement in the checkpoint's pin table), and a case passes only when every tile of a
group changes identically. Positions outside the I/O tile windows (bank-wide settings such as INTERNAL_VREF)
are listed with their tile, if any. Writes decoded.json.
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
    parser.add_argument("pins", type=Path, help="the design's XDC, read for PACKAGE_PIN")
    parser.add_argument("--inputs", default="clk", help="regular expression for the input ports' names")
    parser.add_argument("--toolchain", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    database = xc7target.database(args.toolchain)
    part = database / PART / "part.yaml"
    root = database.parent if (database.parent / "xc7a50t").exists() else database
    tilegrid = json.loads((root / "xc7a50t" / "tilegrid.json").read_text())
    with (database / PART / "package_pins.csv").open() as source:
        pin_site = {row["pin"]: row["site"] for row in csv.DictReader(source)}
    site_tile = {site: name for name, tile in tilegrid.items() for site in tile.get("sites", {})}
    # The IOB tile of each used pad, and the IOI tile of the ILOGIC site on the same row; both are keyed by the
    # pads the design uses, as the row parity within the tile.
    used = defaultdict(set)
    for pin, port in re.findall(r"PACKAGE_PIN (\w+)\b.*\[get_ports \{?(\w+)", args.pins.read_text()):
        site = pin_site[pin]
        x, y = re.fullmatch(r"IOB_X(\d+)Y(\d+)", site).groups()
        for member in (site_tile[site], site_tile.get(f"ILOGIC_X{x}Y{y}")):
            if member:
                used[member].add((int(y) % 2, "in" if re.fullmatch(args.inputs, port) else "out/io"))
    # Tiles with no used pad still take bank-wide settings; they form groups of their own (pads ()).
    io_tiles = {name for name, tile in tilegrid.items()
                if re.match(r"[LR]IO[BI]", tile["type"]) and "CLB_IO_CLK" in tile.get("bits", {})}
    # Unused tiles are grouped by bank: one column, 50 rows.
    for name in io_tiles:
        if name not in used:
            x, y = map(int, re.search(r"_X(\d+)Y(\d+)$", name).groups())
            used[name] = {("bank", x, y // 50, y % 50 if "SING" in name else None)}
    windows = []
    for name, tile in tilegrid.items():
        block = tile.get("bits", {}).get("CLB_IO_CLK")
        if block:
            windows.append((int(block["baseaddr"], 16), block["frames"], block["offset"], block["words"], name,
                            tile["type"]))

    def locate(frame, word):
        for base, frames, offset, words, name, kind in windows:
            if base <= frame < base + frames and offset <= word < offset + words:
                return name, kind, frame - base, word - offset
        return None

    def image(case):
        return {(int(f, 16), w, b) for f, w, b in read_stream(args.toolchain, part, args.run / f"{case}.bit")}

    with (args.run / "settings.tsv").open() as source:
        cases = list(dict.fromkeys(row["case"] for row in csv.DictReader(source, delimiter="\t")))
    rerouted = set()
    if (args.run / "rejected.tsv").exists():
        with (args.run / "rejected.tsv").open() as source:
            rerouted = {line.split("\t")[0] for line in source if line.rstrip("\n").endswith("\trerouted")}
    base = image("base")
    decoded, outside, checks, ignored = defaultdict(list), defaultdict(list), {}, {}
    for case in cases:
        if case == "base" or not (args.run / f"{case}.bit").exists():
            continue
        delta = image(case) ^ base
        per_tile = defaultdict(set)
        ignored[case] = 0
        for frame, word, bit in delta:
            where = locate(frame, word)
            key = f"{frame:08x}_{word:03d}_{bit:02d}"
            if where is None:
                outside[key].append(case)
                continue
            name, kind, rel_frame, rel_word = where
            if not re.match(r"[LR]IO|HCLK_IOI", kind):
                # Routing: ignored in a rerouted case, a failure in any other.
                ignored[case] += 1
                continue
            per_tile[name].add((rel_frame, rel_word * 32 + bit))
            decoded[key].append(case)
        groups = defaultdict(lambda: defaultdict(list))
        for member, pads in used.items():
            pattern = frozenset(per_tile.get(member, ()))
            groups[tilegrid[member]["type"], tuple(sorted(pads))][pattern].append(member)
        inconsistent = {f"{kind}/{pads}": len(patterns) for (kind, pads), patterns in groups.items()
                        if len(patterns) > 1}
        stray = sorted({name for name in per_tile if name not in used})
        checks[case] = {"changed": len(delta), "inconsistent_groups": inconsistent, "other_tiles": stray,
                        "rerouted": case in rerouted, "non_io_changes": ignored[case]}
    report = {"cases": len(checks), "decoded_positions": len(decoded), "outside_windows": len(outside),
              "failed_cases": sorted(c for c, v in checks.items()
                                     if v["inconsistent_groups"] or (v["non_io_changes"] and not v["rerouted"])),
              "checks": checks, "decoded": {k: sorted(v) for k, v in sorted(decoded.items())},
              "outside": {k: sorted(v) for k, v in sorted(outside.items())}}
    (args.run / "decoded.json").write_text(json.dumps(report, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: report[k] for k in ("cases", "decoded_positions", "outside_windows", "failed_cases")}))


if __name__ == "__main__":
    main()
