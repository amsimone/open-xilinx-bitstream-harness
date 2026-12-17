#!/usr/bin/env python3
"""Verify per-pair pseudo-differential output settings on Basys 3."""

import argparse
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import position
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from transfer_io_differential_slots import PINS as RIGHT_PINS, TILES as RIGHT_TILES, relative
from verify_io_differential_slots import PINS as LEFT_PINS, TILES as LEFT_TILES
from verify_io_differential_slots import cases, changes, relative_fields, shared_fields, to_absolute, to_relative, translated
from verify_ram_reference import compact_masks
import xc7target


STANDARDS = {"DIFF_HSTL_I": "hstl-i", "DIFF_HSTL_II": "hstl-ii",
             "DIFF_SSTL15": "sstl15", "DIFF_SSTL15_R": "sstl15-r"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("predict", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("checkpoint", type=Path)
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument("--uniform", type=Path)
    sources.add_argument("--model", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    db = xc7target.database(args.openxc7)
    part = db / PART / "part.yaml"
    grid = Database(str(db), PART).grid()
    tiles, pins = (RIGHT_TILES, RIGHT_PINS) if args.model else (LEFT_TILES, LEFT_PINS)
    windows = [grid.gridinfo_at_tilename(tile).bits[BlockType.CLB_IO_CLK] for tile in tiles]
    source_metadata = {}
    verified = set()
    if args.uniform:
        inputs = {mode: args.uniform / f"{name}.bit" for mode, name in STANDARDS.items()}
        baseline_path = inputs["DIFF_HSTL_I"]
        baseline = read_stream(args.openxc7, part, baseline_path)
        patterns = {}
        for mode, path in inputs.items():
            fields = changes(baseline, read_stream(args.openxc7, part, path))
            local = relative_fields(fields, windows[0])
            if shared_fields(fields, windows) or any(relative_fields(fields, window) != local for window in windows):
                raise ValueError(f"The pseudo-differential output setting {mode} varies outside its common pair pattern")
            patterns[mode] = local
            verified.update(fields)
        source_metadata["uniform_inputs_sha256"] = {mode: digest(path) for mode, path in inputs.items()}
    else:
        source = json.loads(args.model.read_text())
        if (source["part"] != PART or source["status"] != "controlled-io-pseudo-differential-verified"
                or source["bank"] != 14 or source["part_yaml_sha256"] != digest(part)):
            raise ValueError("Expected a verified Bank 14 pseudo-differential output model")
        baseline_path = args.run / "reference.bit"
        baseline = read_stream(args.openxc7, part, baseline_path)
        patterns = {mode: relative(fields) for mode, fields in source["relative_assignments"].items()}
        source_metadata["source_model_sha256"] = digest(args.model)

    plan_path = args.run / "mixed-differential-cases.tsv"
    settings = cases(plan_path, STANDARDS)
    expected = {case: {coord: value for window, mode in zip(windows, modes)
                       for coord, value in translated(patterns[mode], window).items()}
                for case, modes in settings.items()}
    plan = {
        **TOOL, **source_metadata, "bank": 34 if args.model else 14,
        "scope": "Fixed pseudo-differential output pairs with unchanged placement and routing",
        "baseline_sha256": digest(baseline_path), "part_yaml_sha256": digest(part), "cases_sha256": digest(plan_path),
        "checkpoint_sha256": digest(args.checkpoint),
        "vivado_driver_sha256": digest(Path(__file__).with_name("io_differential_output_slots.tcl")),
        "tiles_by_pair": tiles, "pins_by_pair": [list(pair) for pair in pins],
        "relative_assignments": {mode: to_relative(fields) for mode, fields in patterns.items()},
        "cases": {case: {"modes": modes, "predicted": to_absolute(expected[case])} for case, modes in settings.items()},
    }
    manifest = args.run / "pseudo-differential-predictions.json"
    if args.phase == "predict":
        manifest.write_text(json_text(plan))
        return
    if json.loads(manifest.read_text()) != plan:
        raise ValueError("The saved pseudo-differential predictions changed")
    for name, fields in expected.items():
        path = args.run / f"{name}.bit"
        actual = changes(baseline, read_stream(args.openxc7, part, path))
        if actual != fields:
            difference = sorted(actual.keys() ^ fields.keys())
            raise ValueError(f"Pseudo-differential frame data differ for {name} at "
                             f"{position(difference[0]) if difference else 'a predicted polarity'}")
        plan["cases"][name]["bitstream_sha256"] = digest(path)
        verified.update(fields)
    report = {**plan, "status": "controlled-io-pseudo-differential-verified", "positions": len(verified),
              "prediction_sha256": digest(manifest), "controlled_frame_masks": compact_masks(verified)}
    (args.run / "pseudo-differential-verification.json").write_text(json_text(report))
    print(f"Verified {len(expected)} pseudo-differential mixtures across {len(verified)} positions")


if __name__ == "__main__":
    main()
