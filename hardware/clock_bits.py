#!/usr/bin/env python3
"""Write the settings of clock_bench.py into the bits of its base design, from the definitions, and compare with Vivado's twins."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / "vivado"))
from check_clock_counters import expected, tables_of
from clock_bench import KIND, OUTPUTS
from fasm_to_ledger import Rows
from patch_routes import ledger
from slicem_wide_ram import read_stream
import xc7target


def fields(which, settings, shipped):
    """{row without its primitive: value} for every counter, the power, lock and filter registers and the shared fine phase."""
    result = {}
    s = {"primitive": KIND[which]} | settings
    names = lambda output, field: {f"{output}{f'_{part}' if part else ''}{f'_{field}' if field else ''}" for part in ("", "CLKOUT1", "CLKOUT2", "CLKOUT2_FRACTIONAL", "DIVCLK")}
    for output, values in expected(s, set(OUTPUTS[which]), shipped):
        for field, value in values.items():
            for name in names(output, field):
                result[name] = value
    if which == "mmcm":
        fine = [o for o in OUTPUTS[which] if s.get(f"{o}_USE_FINE_PS") == "TRUE"]
        divide = lambda o: s.get(f"{o}_DIVIDE", 1)
        result["FINE_PS_FRAC"] = round(s[f"{fine[0]}_PHASE"] * divide(fine[0]) / 360 * 56) % 56 if fine else 0
    return result


def apply(rows, tile, which, settings, shipped):
    """(positions that these settings own, positions that they set, names of the rows used)"""
    wanted_values = fields(which, settings, shipped)
    owned, wanted, used = set(), set(), set()
    for table in rows.rows[rows.grid[tile]["type"]].values():
        for name in table:
            found = re.fullmatch(rf"{KIND[which]}\.(\w+)(?:\[(\d+)\])?", name)
            if not found or found[1] not in wanted_values:
                continue
            at = rows.positions(tile, name)
            owned |= set(at)
            used.add(found[1])
            if wanted_values[found[1]] >> int(found[2] or 0) & 1:
                wanted |= {position for position, value in at.items() if value}
    return owned, wanted, used


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("settings", type=Path)
    parser.add_argument("base", type=Path, help="folder with base.bit and cells.tsv")
    parser.add_argument("twins", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--vivado", type=Path, required=True, help="installation directory with data/ip, for the lock and filter tables")
    parser.add_argument("--assembler", type=Path)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    rows, part, shipped = Rows(args.repository, args.revision, args.openxc7), xc7target.part_yaml(args.openxc7), tables_of(args.vivado)
    read = lambda path: {(int(frame, 16), word * 32 + bit) for frame, word, bit in read_stream(args.openxc7, part, path)}
    base, tiles = read(args.base / "base.bit"), {cell: tile for cell, _, tile in (line.split("\t") for line in (args.base / "cells.tsv").read_text().splitlines())}
    args.output.mkdir(exist_ok=True)
    layout = args.output / "layout.txt"
    if args.assembler and not layout.exists():
        subprocess.run([sys.executable, Path(__file__).parents[1] / "openxc7/export-part-layout.py", part, layout], check=True)
    for variant, chosen in enumerate(json.loads(args.settings.read_text())):
        ours, total, name_of = set(base), 0, {}
        for which, settings in chosen.items():
            owned, wanted, used = apply(rows, tiles[which], which, settings, shipped)
            ours, total = ours - owned | wanted, total + len(owned)
            for table in rows.rows[rows.grid[tiles[which]]["type"]].values():
                for name in table:
                    for at in rows.positions(tiles[which], name) if name.startswith(KIND[which]) else ():
                        name_of.setdefault(at, name)
        note, twin = "", args.twins / f"twin-{variant}.bit"
        if twin.exists():
            theirs = read(twin)
            note = f"{len(ours ^ theirs)} positions differ from Vivado {[(name_of.get(p, p), 'ours' if p in ours else 'Vivado') for p in sorted(ours ^ theirs)][:6]}"
        print(f"variant {variant}: {total} positions written, {note}", flush=True)
        if args.assembler:
            table, stream = args.output / f"{variant}.tsv", args.output / f"{variant}.bin"
            table.write_text(ledger(ours))
            stream.unlink(missing_ok=True)
            subprocess.run([args.assembler, "assemble", "--crc", layout, table, stream], check=True)
            table.unlink()


if __name__ == "__main__":
    main()
