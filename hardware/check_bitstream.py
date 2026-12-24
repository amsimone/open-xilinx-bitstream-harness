#!/usr/bin/env python3
"""Decide whether a bitstream may be loaded on a board (part in XC7_PART). Vivado's design rules do not see edited or foreign bitstreams.

It fails if a set position has no explanation, if a wire has two sources, or if a pad outside --outputs can drive.
"""

import argparse
import csv
from collections import defaultdict
import io
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / "vivado"))
from fasm_to_ledger import Rows
from slicem_wide_ram import read_stream
from verify_upstream_update import database
import xc7target


def present(rows, bits):
    """{tile: {feature: (wanted, clear)}} of the rows that match in full, and the set positions that none explains."""
    have = {(int(frame, 16), word * 32 + bit) for frame, word, bit in bits}
    # The frame ECC is computed from the rest.
    have = {(frame, bit) for frame, bit in have if not 50 * 32 <= bit < 50 * 32 + 13}
    by_frame = defaultdict(set)
    for frame, bit in have:
        by_frame[frame].add(bit)
    found, explained = defaultdict(dict), set()
    for tile, value in rows.grid.items():
        for block, area in value["bits"].items():
            base, start, words = int(area["baseaddr"], 16), area["offset"] * 32, area["words"] * 32
            mine = {(m, b - start) for m in range(area["frames"]) for b in by_frame.get(base + m, ()) if start <= b < start + words}
            if not mine:
                continue
            alias = area.get("alias")
            kind, shift = (alias["type"], alias["start_offset"] * 32) if alias else (value["type"], 0)
            for name, (wanted, clear) in rows.rows[kind].get(block, {}).items():
                if wanted and all((m, b - shift) in mine for m, b in wanted) and not any((m, b - shift) in mine for m, b in clear):
                    found[tile][name] = wanted, clear
                    explained |= {(base + m, start + b - shift) for m, b in wanted}
    return found, have - explained


def two_sources(found):
    """Wires with two matching sources, unless one source's positions include the other's."""
    result = []
    for tile, features in found.items():
        by_wire = defaultdict(list)
        for name, (wanted, _) in features.items():
            if name.count(".") == 1 and re.search(r"[A-Z]", name.split(".")[1]) and re.match(r"(INT|CLK|HCLK|CMT|[LR]IOI|BRAM|DSP)", tile) and name.split(".")[1] not in ("USED", "IN_USE") and not name.startswith("ENABLE_BUFFER."):
                by_wire[name.split(".")[0]].append((name, set(wanted)))
        for wire, items in by_wire.items():
            tops = [name for name, wanted in items if not any(wanted < other for _, other in items)]
            if len(tops) > 1:
                result.append(f"{tile} {' '.join(sorted(tops))}")
    return result


def driving_pads(rows, found, pins):
    """Package pins whose output buffer is on. Unbonded pads appear as their site."""
    site_pin = {row["site"]: row["pin"] for row in csv.DictReader(io.StringIO(pins))}
    result = set()
    for tile, features in found.items():
        if "IOB33" not in tile:
            continue
        sites = sorted(rows.grid[tile]["sites"], key=lambda site: int(site.rsplit("Y", 1)[1]))
        for name in features:
            match = re.match(r"IOB_Y([01])\..*(DRIVE|\.OUT|OUTPUT|TMDS_33\.OUT|LVDS_25\.OUT)", name)
            if match:
                number = int(match[1])
                chosen = [site for site in sites if int(site.rsplit("Y", 1)[1]) % 2 == number] or sites
                result.add(site_pin.get(chosen[0], chosen[0]))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("bitstream", type=Path)
    parser.add_argument("--outputs", nargs="*", default=[], help="package pins that may drive")
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    rows = Rows(args.repository, args.revision, args.openxc7)
    found, unexplained = present(rows, read_stream(args.openxc7, xc7target.part_yaml(args.openxc7), args.bitstream))
    pads = driving_pads(rows, found, database(args.repository, args.revision, f"{xc7target.PART}/package_pins.csv"))
    double = two_sources(found)
    print(f"{sum(map(len, found.values()))} features, {len(unexplained)} unexplained positions, {len(double)} wires with two sources, driving pads: {' '.join(sorted(pads))}")
    for item in double[:10] + [f"{frame:08x} {bit}" for frame, bit in sorted(unexplained)[:10]]:
        print(item)
    if unexplained or double or pads - set(args.outputs):
        raise SystemExit(f"DO NOT LOAD. Unexpected pads: {sorted(pads - set(args.outputs))}")
    print("OK to load")


if __name__ == "__main__":
    main()
