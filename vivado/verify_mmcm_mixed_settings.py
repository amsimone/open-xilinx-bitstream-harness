#!/usr/bin/env python3
"""Check combined MMCM settings against independently measured frame changes."""

import argparse
import csv
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_mmcm_integer_waveform import TILES, encoded_payload
from verify_ram_reference import compact_masks
import xc7target


CASES = {
    "frac0_phase_mixed": (("fractional", "out125"), ("integer", "phase_mixed")),
    "frac0_duty_mixed": (("fractional", "out375"), ("integer", "duty_mixed")),
    "fractional_feedback_negative_phase": (("fractional", "fb125"), ("integer", "phase3_neg_quarter")),
    "fractional_feedback_output0_phase": (("fractional", "fb625"), ("integer", "output0_one")),
    "both_fractional_short_duty": (("fractional", "both"), ("integer", "duty1_short")),
    "fine_phase_mixed": (("boolean", "fine0"), ("integer", "phase_mixed")),
    "fine_duty_mixed": (("boolean", "fine0"), ("integer", "duty_mixed")),
    "cascade_duty_mixed": (("boolean", "cascade"), ("integer", "duty_mixed")),
}


def native_settings(path):
    with path.open() as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    if len({row["case"] for row in rows}) != len(rows) or any(row["status"] != "generated" for row in rows):
        raise ValueError(f"The fixed MMCM sweep has an unsuccessful setting in {path}")
    return {row["case"]: row["settings"] for row in rows}


def predict(args, read):
    archives = {name: getattr(args, name) for name in ("fractional", "integer", "boolean")}
    baselines = {name: read(path / "base.bit") for name, path in archives.items()}
    settings = {name: native_settings(path / "settings.tsv") for name, path in archives.items()}
    configs = {"base": ""}
    predictions = {}
    for name, cases in CASES.items():
        combined, provenance = {}, []
        for group, case in cases:
            archive = archives[group]
            stream = archive / f"{case}.bit"
            delta = changes(baselines[group], read(stream))
            if any(combined[key] != delta[key] for key in combined.keys() & delta.keys()):
                raise ValueError(f"Incompatible independent changes in {name}")
            combined.update(delta)
            provenance.append({"case": case, "baseline_bit_sha256": digest(archive / "base.bit"),
                               "variant_bit_sha256": digest(stream)})
        configs[name] = " ".join(settings[group][case] for group, case in cases)
        predictions[name] = {"signed_frame_delta": to_absolute(combined), "sources": provenance}
    return configs, predictions


def compare_open(args, read, grid, predictions):
    builds = {case: Path(build) for case, build in args.build}
    if not builds:
        return {}
    for name, build in builds.items():
        module, = json.loads((build / "routed.json").read_text())["modules"].values()
        if module["cells"]["clocks"]["attributes"]["NEXTPNR_BEL"] != "MMCME2_ADV_X1Y0/MMCME2_ADV":
            raise ValueError(f"The open MMCM is outside the lower site in {name}")
    base_build = builds.pop("base")
    baseline = read(base_build / "design.bit")
    encoded_payload(base_build)
    window = grid.gridinfo_at_tilename(TILES[0]).bits[BlockType.CLB_IO_CLK]
    evidence = {}
    for name, build in sorted(builds.items()):
        stream = build / "design.bit"
        actual = changes(baseline, read(stream))
        cmt = {coord: bit for coord, bit in actual.items()
               if window.base_address <= int(coord[0], 16) < window.base_address + window.frames
               and window.offset <= coord[1] < window.offset + window.words}
        if to_absolute(cmt) != predictions[name]["signed_frame_delta"]:
            raise ValueError(f"The open MMCM frame changes differ in {name}")
        evidence[name] = {"open_bitstream_sha256": digest(stream), "rust_payload_sha256": encoded_payload(build),
                          "changes_outside_cmt": len(actual) - len(cmt)}
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("predict", "verify"))
    parser.add_argument("run", type=Path)
    for name in ("integer", "fractional", "boolean"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--build", nargs=2, action="append", default=[], metavar=("CASE", "OPEN_BUILD"))
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if args.build and (len(dict(args.build)) != len(args.build) or "base" not in dict(args.build)):
        parser.error("Open cases require a base build and unique case names")
    if set(dict(args.build)) - CASES.keys() - {"base"}:
        parser.error("Unknown open MMCM combination")
    database = xc7target.database(args.openxc7)
    part = database / PART / "part.yaml"
    grid = Database(database, PART).grid()
    read = lambda path: read_stream(args.openxc7, part, path)
    configs, predictions = predict(args, read)
    sealed = args.run / "predictions.json"
    if args.phase == "predict":
        args.run.mkdir(parents=True, exist_ok=True)
        (args.run / "controls.tsv").write_text("".join(f"{name}\t{value}\n" for name, value in configs.items()))
        sealed.write_text(json_text(predictions))
        return
    if predictions != json.loads(sealed.read_text()) or configs != native_settings(args.run / "settings.tsv"):
        raise ValueError("The native sweep settings or the sealed predictions differ")
    base = read(args.run / "base.bit")
    positions, cases = set(), {}
    for name, prediction in predictions.items():
        stream = args.run / f"{name}.bit"
        delta = changes(base, read(stream))
        if to_absolute(delta) != prediction["signed_frame_delta"]:
            raise ValueError(f"The full native frame change differs in {name}")
        positions.update(delta)
        cases[name] = {**prediction, "bitstream_sha256": digest(stream)}
    report = {**TOOL, "status": "controlled-mmcm-mixed-settings-verified", "tile": TILES[0], "cases": cases,
              "verification": "exact-decoded-frame-data-match", "positions": len(positions),
              "controlled_frame_masks": compact_masks(positions), "prediction_sha256": digest(sealed),
              "part_yaml_sha256": digest(part), "driver_sha256": digest(Path(__file__)),
              "native_baseline_sha256": digest(args.run / "base.bit"),
              "open_cmt_comparisons": compare_open(args, read, grid, predictions)}
    print(json_text(report), end="")


if __name__ == "__main__":
    main()
