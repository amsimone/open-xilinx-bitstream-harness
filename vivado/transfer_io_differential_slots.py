#!/usr/bin/env python3
"""Verify transfer of differential output standard slots to Bank 34."""

import argparse
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import coordinate
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import cases, changes, predict, to_absolute
from verify_ram_reference import compact_masks
import xc7target


TILES = [f"RIOB33_X43Y{y}" for y in (39, 25, 31, 23)]
PINS = [("V2", "W2"), ("W5", "W4"), ("U3", "U2"), ("W7", "W6")]


def relative(fields):
    positions = {}
    for name, value in fields.items():
        minor, offset = map(int, name.split("_"))
        positions[minor, offset // 32, offset % 32] = value
    return positions


def translate_bank(fields, shift):
    positions = {}
    for name, value in fields.items():
        frame, word, bit = coordinate(name)
        positions[f"{int(frame, 16) + shift:08x}", word, bit] = value
    return positions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("predict", "verify"))
    parser.add_argument("model", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    db = xc7target.database(args.openxc7)
    part = db / PART / "part.yaml"
    grid = Database(str(db), PART).grid()
    source = json.loads(args.model.read_text())
    if (source["status"] != "controlled-io-differential-slots-verified" or source["part"] != PART
            or source["part_yaml_sha256"] != digest(part)):
        raise ValueError("Expected the verified Bank 14 model for the pinned part")
    windows = [grid.gridinfo_at_tilename(tile).bits[BlockType.CLB_IO_CLK] for tile in TILES]
    original = grid.gridinfo_at_tilename(source["tiles_by_pair"][0]).bits[BlockType.CLB_IO_CLK]
    shift = windows[0].base_address - original.base_address
    model = (
        {mode: relative(fields) for mode, fields in source["per_pair_standard_changes"].items()},
        {mode: translate_bank(fields, shift) for mode, fields in source["primary_bank_changes"].items()},
        {mode: translate_bank(fields, shift) for mode, fields in source["secondary_bank_changes"].items()},
        relative(source["secondary_pair_selector"]),
    )
    baseline_path = args.run / "reference.bit"
    plan_path = args.run / "mixed-differential-cases.tsv"
    settings = cases(plan_path)
    expected = {case: predict(modes, windows, model) for case, modes in settings.items()}
    plan = {
        **TOOL, "scope": "Independent true differential output pairs in Basys 3 Bank 34",
        "pins_by_pair": [list(pair) for pair in PINS], "tiles_by_pair": TILES,
        "baseline_sha256": digest(baseline_path), "checkpoint_sha256": digest(args.run / "reference.dcp"),
        "source_model_sha256": digest(args.model), "cases_sha256": digest(plan_path),
        "part_yaml_sha256": digest(part),
        "cases": {case: {"modes": modes, "predicted": to_absolute(expected[case])}
                  for case, modes in settings.items()},
    }
    manifest = args.run / "io-slot-transfer-predictions.json"
    if args.phase == "predict":
        manifest.write_text(json_text(plan))
        return
    if json.loads(manifest.read_text()) != plan:
        raise ValueError("The saved Bank 34 output slot predictions changed")
    baseline = read_stream(args.openxc7, part, baseline_path)
    confirmed = set()
    for case, fields in expected.items():
        path = args.run / f"{case}.bit"
        actual = changes(baseline, read_stream(args.openxc7, part, path))
        if actual != fields:
            raise ValueError(f"The complete frame data differs for {case}")
        plan["cases"][case]["bitstream_sha256"] = digest(path)
        confirmed.update(fields)
    report = {**plan, "status": "controlled-io-differential-slots-verified",
              "verification": "exact-decoded-frame-data-match", "prediction_sha256": digest(manifest),
              "positions": len(confirmed), "controlled_frame_masks": compact_masks(confirmed)}
    (args.run / "io-slot-transfer-verification.json").write_text(json_text(report))
    print(f"Verified {len(expected)} Bank 34 differential mixtures at {len(confirmed)} changing positions")


if __name__ == "__main__":
    main()
