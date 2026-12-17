#!/usr/bin/env python3
"""Predict the four LUT2 masks for a routed CLBLL build from Project X-Ray."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from prjxray.db import Database
import xc7target


def site_x(site_name):
    return int(re.fullmatch(r"SLICE_X([0-9]+)Y[0-9]+", site_name)[1])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("cell")
    parser.add_argument("output", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    ledger = json.loads((args.build / "build-ledger.json").read_text())
    cells = [cell for cell in ledger["routed_luts"] if cell["cell"] == args.cell]
    if len(cells) != 1 or cells[0]["primitive"] != "LUT2":
        raise SystemExit("Expected one routed LUT2 with the requested name")
    cell = cells[0]
    site, bel = cell["bel"].split("/")
    if not re.fullmatch(r"[ABCD]6LUT", bel):
        raise SystemExit("Expected a six-input LUT BEL")
    pins = cell["physical_input_pins"]
    if set(pins) != {"I0", "I1"} or any(not re.fullmatch(r"A[1-6]", pin) for pin in pins.values()):
        raise SystemExit("Expected physical A1-A6 pins for both inputs")
    pin0, pin1 = (int(pins[name][1]) - 1 for name in ("I0", "I1"))

    root = xc7target.database(args.openxc7)
    grid = Database(str(root), ledger["build"]["part"]).grid()
    for tile in grid.tiles():
        info = grid.gridinfo_at_tilename(tile)
        if site in info.sites:
            break
    else:
        raise SystemExit(f"Site {site} is absent from the tile grid")
    if not info.tile_type.startswith("CLBLL_") or info.sites[site] != "SLICEL":
        raise SystemExit("This prediction covers SLICEL sites in CLBLL tiles")
    site_index = sorted(info.sites, key=site_x).index(site)
    feature = f"{info.tile_type}.SLICEL_X{site_index}.{bel[0]}LUT.INIT"
    segbits = grid.get_tile_segbits_at_tilename(tile)
    entries = [[] for _ in range(4)]
    for address in range(64):
        records = tuple(segbits.feature_to_bits(info.bits, feature, address))
        if len(records) != 1 or not records[0][1].isset:
            raise SystemExit(f"Expected one set bit for {feature}[{address}]")
        _, bit = records[0]
        index = ((address >> pin0) & 1) | (((address >> pin1) & 1) << 1)
        entries[index].append([f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32])

    prediction = {
        "site": site,
        "bel": f"SLICEL.{bel}",
        "input_pin_map": [f"{name}:{pins[name]}" for name in sorted(pins)],
        "init": int(cell["init"], 2),
        "fasm_sha256": sha256((args.build / "design.fasm").read_bytes()).hexdigest(),
        "routed_design_sha256": sha256((args.build / "routed.json").read_bytes()).hexdigest(),
        "reference": "Project X-Ray ALUT.INIT masks and nextpnr physical pin assignment",
        "entries": [sorted(entry) for entry in entries],
    }
    with args.output.open("x") as output:
        json.dump(prediction, output, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
