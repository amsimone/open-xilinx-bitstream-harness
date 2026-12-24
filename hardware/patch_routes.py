#!/usr/bin/env python3
"""Make one bitstream per variant of route_variants.tcl by exchanging routes in the bits of the base design (part in XC7_PART).

Vivado takes no part in this. Each result passes the checks of check_bitstream.py before it is written.
"""

import argparse
from collections import defaultdict
from pathlib import Path
import re
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).parents[1] / "vivado"))
from check_bitstream import driving_pads, present, two_sources
from fasm_to_ledger import Rows
from slicem_wide_ram import read_stream
from verify_upstream_update import database
import xc7target


def read_routes(path):
    """{variant: {oscillator: (delays, pips)}}"""
    result = defaultdict(dict)
    for line in path.read_text().splitlines():
        variant, oscillator, *delays, nodes, pips = line.split("\t")
        result[int(variant)][int(oscillator)] = [int(value) for value in delays], pips.split()
    return result


def directed(pips):
    """(tile, source, destination) of each pip."""
    result = []
    for pip in pips:
        if "<<" in pip:
            raise ValueError(f"{pip} does not tell its direction")
        tile, rest = pip.split("/")
        result.append((tile, *re.split(r"->>|->", rest.split(".", 1)[1])))
    return result


class Patcher:
    def __init__(self, rows, base, routes):
        self.rows, self.base, self.original = rows, base, routes

    def route_bits(self, pips):
        """Set positions of a route."""
        bits = set()
        for tile, source, target in directed(pips):
            if tile.startswith("CLB"):
                continue  # fixed wiring between the slice and the interconnect
            row = self.rows.positions(tile, f"{target}.{source}")
            bits |= {position for position, value in (row or {}).items() if value}
        return bits

    def apply(self, routes):
        bits, old = set(self.base), set()
        for oscillator in routes:
            old |= self.route_bits(self.original[oscillator][1])
        # A bank of selectors can share positions with a neighbour, so the old route must be in the base in full.
        if not old <= self.base:
            raise ValueError("the original route is not in the base design")
        bits -= old
        for oscillator, (_, pips) in routes.items():
            bits |= self.route_bits(pips)
        return bits


def ledger(bits):
    fields = ";".join(f"{frame:08x}_{bit // 32}_{bit % 32}=1" for frame, bit in sorted(bits) if not 1600 <= bit < 1613)
    return f"feature\tindex\torigin\ttile_type\txray_status\tframe_bits\nall\t0\tpatch\tnone\tbit_mapping\t{fields}\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base", type=Path)
    parser.add_argument("routes", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--assembler", type=Path, required=True)
    parser.add_argument("--outputs", nargs="*", default=[])
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    rows, part = Rows(args.repository, args.revision, args.openxc7), xc7target.part_yaml(args.openxc7)
    read = lambda path: {(int(frame, 16), word * 32 + bit) for frame, word, bit in read_stream(args.openxc7, part, path)}
    routes, pins = read_routes(args.routes), database(args.repository, args.revision, f"{xc7target.PART}/package_pins.csv")
    patcher = Patcher(rows, read(args.base), routes[-1])
    args.output.mkdir(exist_ok=True)
    layout = args.output / "layout.txt"
    if not layout.exists():
        subprocess.run([sys.executable, Path(__file__).parents[1] / "openxc7/export-part-layout.py", part, layout], check=True)
    for variant in sorted(set(routes) - {-1}):
        start = time.time()
        chosen = routes[variant]
        bits = patcher.apply(chosen)
        patched = time.time() - start
        found, unexplained = present(rows, [(f"{frame:08x}", bit // 32, bit % 32) for frame, bit in bits])
        double, pads = two_sources(found), driving_pads(rows, found, pins)
        if unexplained or double or pads - set(args.outputs):
            print(f"variant {variant} REJECTED: {len(unexplained)} unexplained, {double[:4]}, pads {pads - set(args.outputs)}")
            continue
        table, stream = args.output / f"{variant}.tsv", args.output / f"{variant}.bin"
        table.write_text(ledger(bits))
        stream.unlink(missing_ok=True)
        subprocess.run([args.assembler, "assemble", "--crc", layout, table, stream], check=True)
        table.unlink()
        reference = args.routes.parent / f"variant-{variant}.bit"
        note = ""
        if reference.exists():
            ecc = lambda values: {(f, b) for f, b in values if not 1600 <= b < 1613}
            theirs = ecc(read(reference))
            note = f", against Vivado: {len(ecc(bits) - theirs)} only ours, {len(theirs - ecc(bits))} only Vivado, of {len(theirs)}"
        print(f"variant {variant}: {len(chosen)} routes, patched in {1000 * patched:.0f} ms{note}", flush=True)


if __name__ == "__main__":
    main()
