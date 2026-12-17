#!/usr/bin/env python3
"""Predict and check the two differential output standard settings in Bank 14."""

import argparse
import csv
import json
from pathlib import Path
import subprocess

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import position
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_ram_reference import compact_masks
import xc7target


TILES = [f"LIOB33_X0Y{y}" for y in (11, 3, 19, 43)]
PINS = [("V16", "V17"), ("U15", "U16"), ("U19", "V19"), ("E18", "E19")]
STANDARDS = ("LVDS_25", "RSDS_25", "PPDS_25", "MINI_LVDS_25")


def cases(path, standards=STANDARDS):
    with path.open() as source:
        table = {row["case"]: [row[f"mode{index}"] for index in range(4)]
                 for row in csv.DictReader(source, delimiter="\t")}
    if not table or any(not set(modes) <= set(standards) or len(set(modes)) > 2 for modes in table.values()):
        raise ValueError(f"Unexpected differential standards in {path}")
    return table


def local(coord, window):
    frame, word, bit = coord
    minor, offset = int(frame, 16) - window.base_address, word - window.offset
    if 0 <= minor < window.frames and 0 <= offset < window.words:
        return minor, offset, bit
    return None


def translated(fields, window):
    return {(f"{window.base_address + frame:08x}", window.offset + word, bit): value
            for (frame, word, bit), value in fields.items()}


def relative_fields(delta, window):
    return {relative: value for coord, value in delta.items() if (relative := local(coord, window)) is not None}


def shared_fields(delta, windows):
    return {coord: value for coord, value in delta.items() if all(local(coord, window) is None for window in windows)}


def changes(baseline, observed):
    return {coord: int(coord in observed) for coord in baseline ^ observed}


def to_absolute(fields):
    return {position(coord): value for coord, value in sorted(fields.items())}


def to_relative(fields):
    return {f"{minor:02d}_{word * 32 + bit:02d}": value for (minor, word, bit), value in sorted(fields.items())}


def extract(uniform, mixed, windows):
    per_standard = {mode: relative_fields(delta, windows[0]) for mode, delta in uniform.items()}
    primary_bank = {mode: shared_fields(delta, windows) for mode, delta in uniform.items()}
    for mode, delta in uniform.items():
        fields = primary_bank[mode].copy()
        for window in windows:
            fields.update(translated(per_standard[mode], window))
        if fields != delta:
            raise ValueError(f"Uniform {mode} checked output pairs differ")
    # Pair 1 uses LVDS as the second standard in mixed-a. Its uniform
    # LVDS differential is empty, leaving only the local slot selection.
    slot = relative_fields(mixed["mixed-a"], windows[1])
    if not slot:
        raise ValueError("The second LVDS standard did not change its local selector")
    secondary_bank = {"LVDS_25": shared_fields(mixed["mixed-a"], windows),
                      "PPDS_25": shared_fields(mixed["mixed-c"], windows)}
    for mode in ("RSDS_25", "MINI_LVDS_25"):
        if mode in primary_bank:
            if primary_bank[mode] != primary_bank["LVDS_25"]:
                raise ValueError(f"The uniform {mode} and LVDS_25 bank settings differ")
            secondary_bank[mode] = secondary_bank["LVDS_25"]
    return per_standard, primary_bank, secondary_bank, slot


def predict(modes, windows, model):
    per_standard, primary_bank, secondary_bank, slot = model
    primary = modes[0]
    fields = primary_bank[primary].copy()
    for mode in set(modes) - {primary}:
        fields.update(secondary_bank[mode])
    for window, mode in zip(windows, modes):
        pair = per_standard[mode].copy()
        if mode != primary:
            pair.update(slot)
        fields.update(translated(pair, window))
    return fields


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("predict", "verify"))
    parser.add_argument("baseline", type=Path)
    parser.add_argument("extraction", type=Path)
    parser.add_argument("held_out", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    db = xc7target.database(args.openxc7)
    part = db / PART / "part.yaml"
    grid = Database(str(db), PART).grid()
    windows = [grid.gridinfo_at_tilename(tile).bits[BlockType.CLB_IO_CLK] for tile in TILES]
    plan_name = "mixed-differential-cases.tsv"
    calibration = cases(args.extraction / plan_name)
    trials = cases(args.held_out / plan_name)
    if calibration.get("mixed-a") != ["RSDS_25", "LVDS_25", "LVDS_25", "RSDS_25"] or \
            calibration.get("mixed-c") != ["LVDS_25", "PPDS_25", "PPDS_25", "LVDS_25"]:
        raise ValueError("Unexpected differential extraction fixture")
    if set(map(tuple, calibration.values())) & set(map(tuple, trials.values())):
        raise ValueError("A held-out differential combination also occurs in extraction")
    checkpoint = args.extraction / "reference.dcp"
    if digest(checkpoint) != digest(args.held_out / "reference.dcp"):
        raise ValueError("The held-out cases use a different routed checkpoint")
    baseline = read_stream(args.openxc7, part, args.baseline)
    used_standards = set().union(*calibration.values(), *trials.values())
    uniform = {mode: args.extraction / f"native-{mode}.bit" for mode in STANDARDS
               if mode != "LVDS_25" and mode in used_standards}
    calibration_paths = {case: args.extraction / f"{case}.bit" for case in calibration}
    source_deltas = {case: changes(baseline, read_stream(args.openxc7, part, path))
                     for case, path in (uniform | calibration_paths).items()}
    model = extract({"LVDS_25": {}, **{mode: source_deltas[mode] for mode in uniform}},
                    {case: source_deltas[case] for case in calibration}, windows)
    for case, modes in calibration.items():
        if predict(modes, windows, model) != source_deltas[case]:
            raise ValueError(f"The slot model does not reproduce {case}")
    per_standard, primary_bank, secondary_bank, slot = model
    expected = {case: predict(modes, windows, model) for case, modes in trials.items()}
    plan = {
        **TOOL, "scope": "Four fixed true differential output pairs in Basys 3 Bank 14",
        "pins_by_pair": [list(pair) for pair in PINS], "tiles_by_pair": TILES,
        "baseline_sha256": digest(args.baseline), "checkpoint_sha256": digest(checkpoint),
        "part_yaml_sha256": digest(part),
        "prjxray_db": subprocess.check_output(["git", "-C", db, "rev-parse", "HEAD"], text=True).strip(),
        "extraction_sha256": {case: digest(path) for case, path in (uniform | calibration_paths).items()},
        "extraction_cases": calibration,
        "extraction_plan_sha256": digest(args.extraction / plan_name),
        "held_out_plan_sha256": digest(args.held_out / plan_name),
        "per_pair_standard_changes": {mode: to_relative(fields) for mode, fields in per_standard.items()},
        "secondary_pair_selector": to_relative(slot),
        "primary_bank_changes": {mode: to_absolute(fields) for mode, fields in primary_bank.items()},
        "secondary_bank_changes": {mode: to_absolute(fields) for mode, fields in secondary_bank.items()},
        "cases": {name: {"modes": modes, "predicted": to_absolute(expected[name])} for name, modes in trials.items()},
    }
    manifest = args.held_out / "io-slot-predictions.json"
    if args.phase == "predict":
        manifest.write_text(json_text(plan))
        return
    if json.loads(manifest.read_text()) != plan:
        raise ValueError("The saved output slot predictions changed")
    confirmed = set().union(*(delta.keys() for delta in source_deltas.values()))
    for name, fields in expected.items():
        path = args.held_out / f"{name}.bit"
        actual = changes(baseline, read_stream(args.openxc7, part, path))
        if actual != fields:
            raise ValueError(f"The complete frame data differs for {name}")
        plan["cases"][name]["bitstream_sha256"] = digest(path)
        confirmed.update(fields)
    report = {**plan, "status": "controlled-io-differential-slots-verified",
              "verification": "exact-decoded-frame-data-match", "prediction_sha256": digest(manifest),
              "positions": len(confirmed), "controlled_frame_masks": compact_masks(confirmed)}
    (args.held_out / "io-slot-verification.json").write_text(json_text(report))
    print(f"Verified {len(expected)} differential mixtures at {len(confirmed)} changing positions")


if __name__ == "__main__":
    main()
