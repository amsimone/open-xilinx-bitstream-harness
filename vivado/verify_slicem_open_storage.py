#!/usr/bin/env python3
"""Verify RAM and SRL words in the routed open build and its Vivado reference."""

import argparse
import json
from pathlib import Path

from prjxray.db import Database

from compare_fasm_replay import position, route_counts
from lut_bank import BELS, PART, digest
from slicem_storage_bank import MODES, lut_positions, mode_positions, predicted_changes
from verify_lut_sweep import decode_bits
import xc7target


TYPES = {
    "RAMD32": "ram32", "RAMD64E": "ram64", "SRLC32E": "srl32", "SRL16E": "srl16",
}


def placed_storage(routed, grid):
    by_site = {site: tile for tile in grid.tiles() for site in grid.gridinfo_at_tilename(tile).sites}
    cells = json.loads(routed.read_text())["modules"]["top"]["cells"]
    placements, settings = {}, {}
    for name, cell in cells.items():
        attrs = cell["attributes"]
        kind = attrs.get("X_ORIG_TYPE", "")
        if kind not in TYPES:
            continue
        base = name.split("/", 1)[0]
        site, bel = attrs["NEXTPNR_BEL"].split("/", 1)
        tile = by_site[site]
        if bel not in BELS or grid.gridinfo_at_tilename(tile).sites[site] != "SLICEM" or base in placements:
            raise ValueError(f"Unexpected open storage placement for {name}")
        mode = TYPES[kind]
        if kind.startswith("RAMD") and any(attrs.get(f"X_ORIG_PORT_A{i + 1}") != f"RADR{i}"
                                          for i in range(MODES[mode][1].bit_length() - 1)):
            raise ValueError(f"Unexpected physical address mapping for {name}")
        placements[base] = site, tile, mode, bel
        value = int(cell["parameters"]["INIT"], 2)
        if not 0 <= value < (1 << MODES[mode][1]):
            raise ValueError(f"Unsupported INIT value for {name}")
        settings[base] = value
    if len(placements) != len(TYPES) or {entry[2] for entry in placements.values()} != set(TYPES.values()):
        raise ValueError("Expected one cell for each of the four SLICEM storage modes")
    return placements, settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "verify"))
    parser.add_argument("build", type=Path)
    parser.add_argument("lut_model", type=Path)
    parser.add_argument("storage_model", type=Path)
    parser.add_argument("patched_compiler", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    run, build = args.run, args.build
    db = Database(str(root), PART)
    lut_model = json.loads(args.lut_model.read_text())
    model = json.loads(args.storage_model.read_text())
    if (lut_model["part"] != PART or lut_model["status"] != "lut-init-bank-extracted" or
            model["part"] != PART or model["status"] != "controlled-slicem-storage-extracted"):
        raise ValueError("Expected the verified LUT6 and SLICEM storage calibrations")
    cells, values = placed_storage(build / "routed.json", db.grid())
    geometry = lut_positions(db, lut_model, cells)
    init = {coord: 0 for positions in geometry.values() for coord in positions}
    for name, changes in predicted_changes(cells, values, model["templates"]).items():
        for index, value in changes:
            init[geometry[name][index]] = value
    controls = mode_positions(db, cells)
    if init.keys() & controls.keys():
        raise ValueError("The SLICEM mode and INIT positions overlap")
    assignments = {**init, **controls}
    record = {
        "part": PART, "vivado": "2026.2", "vivado_build": "6713330",
        "site_count": len({site for site, _, _, _ in cells.values()}),
        "cells": {name: {"site": site, "bel": bel, "mode": mode, "init": values[name]}
                  for name, (site, _, mode, bel) in cells.items()},
        "positions": len(assignments), "lut_model_sha256": digest(args.lut_model),
        "storage_model_sha256": digest(args.storage_model), "compiler_binary_sha256": digest(args.patched_compiler),
        "part_yaml_sha256": digest(part),
        "driver_sha256": digest(Path(__file__).with_name("slicem_storage_reference.tcl")),
        "open_artifacts_sha256": {name: digest(build / name) for name in ("design.bit", "design.fasm", "routed.json",
                                                                          "source.v", "constraints.xdc")},
    }
    files = {
        "placements.tsv": "cell\tsite\tbel\tphysical_ref\n" + "".join(
            f"{name}\t{site}\t{bel}\t{MODES[mode][0]}\n" for name, (site, _, mode, bel) in cells.items()),
        "assignments.json": json.dumps({position(coord): value for coord, value in assignments.items()}, indent=2, sort_keys=True) + "\n",
        "experiment.json": json.dumps(record, indent=2, sort_keys=True) + "\n",
    }
    if args.phase == "prepare":
        run.mkdir()
        for name, contents in files.items():
            (run / name).write_text(contents)
        print(f"Predicted {len(assignments)} SLICEM storage positions in the open fixture")
        return
    if any((run / name).read_text() != contents for name, contents in files.items()) or (
            (run / "actual.tsv").read_text() != files["placements.tsv"]):
        raise ValueError("The open fixture or reference placement differs from the saved predictions")
    for stream in (build / "design.bit", run / "reference.bit"):
        bits = decode_bits(args.openxc7 / "bin/bitread", part, stream)
        mismatches = [position(coord) for coord, value in assignments.items() if (coord in bits) != bool(value)]
        if mismatches:
            raise ValueError(f"{stream.name} differs at {len(mismatches)} positions, including {mismatches[0]}")
    record.update(
        status="held-out-slicem-storage-build-matched", route_counts=route_counts(run / "route-status.rpt"),
        checkpoint_sha256=digest(run / "reference.dcp"), reference_bitstream_sha256=digest(run / "reference.bit"),
        predictions_sha256=digest(run / "assignments.json"), placement_sha256=digest(run / "actual.tsv"),
    )
    (run / "slicem-open-storage-verification.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    field_record = {
        "part": PART, "status": "vivado-field-matched",
        "scope": "One exact physical placement for each of RAM32X1S, RAM64X1S, SRL16E and SRLC32E",
        "matched_positions": sorted(map(position, assignments)),
        "bitstreams_sha256": {"open": record["open_artifacts_sha256"]["design.bit"],
                              "vivado": record["reference_bitstream_sha256"]},
        "compiler_binary_sha256": record["compiler_binary_sha256"],
        "verification_sha256": digest(run / "slicem-open-storage-verification.json"),
    }
    (run / "slicem-open-storage-field-comparison.json").write_text(json.dumps(field_record, indent=2, sort_keys=True) + "\n")
    print(f"OpenXC7 and Vivado matched all {len(assignments)} RAM and SRL positions")


if __name__ == "__main__":
    main()
