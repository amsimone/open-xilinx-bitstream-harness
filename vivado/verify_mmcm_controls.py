#!/usr/bin/env python3
"""Predict and verify the combined MMCM cascade, fine phase and startup controls."""

import argparse
import csv
import json
from pathlib import Path
from shutil import copyfile

from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


CALIBRATION = {"base": "", "cascade": "CLKOUT4_CASCADE TRUE", "fine0": "CLKOUT0_USE_FINE_PS TRUE",
               "startup": "STARTUP_WAIT TRUE"}
MIXTURES = {"cascade_fine": ("cascade", "fine0"), "fine_wait_25": ("fine0", "startup", "divider1_25"),
            "cascade_wait": ("cascade", "startup")}
SETTINGS = {**CALIBRATION, "divider1_25": "CLKOUT1_DIVIDE 25"}


def matrix_text(cases):
    return "".join(f"{case}\t{settings}\n" for case, settings in cases.items())


def verify_table(directory, cases):
    if (directory / "controls.tsv").read_text() != matrix_text(cases):
        raise ValueError(f"Unexpected MMCM case matrix in {directory}")
    with (directory / "settings.tsv").open() as source:
        rows = list(csv.DictReader(source, delimiter="\t"))
    if rows != [{"case": case, "settings": settings, "status": "generated"} for case, settings in cases.items()]:
        raise ValueError(f"Unexpected effective MMCM settings in {directory}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "predict", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--divider-run", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    calibration, heldout = args.run / "calibration", args.run / "heldout"
    mixtures = {case: " ".join(SETTINGS[name] for name in names) for case, names in MIXTURES.items()}
    if args.phase == "prepare":
        args.run.mkdir()
        for directory, cases in ((calibration, CALIBRATION), (heldout, mixtures)):
            directory.mkdir()
            copyfile(Path(__file__).with_name("mmcm_controls_sweep.tcl"), directory / "sweep.tcl")
            (directory / "controls.tsv").write_text(matrix_text(cases))
        return
    if args.divider_run is None:
        parser.error("predict and verify require the verified MMCM divider run")
    verify_table(calibration, CALIBRATION)
    if (heldout / "controls.tsv").read_text() != matrix_text(mixtures):
        raise ValueError("The independent MMCM mixtures changed")
    divider = args.divider_run
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    model = json.loads((divider / "divider-verification.json").read_text())
    odd = divider / "divider1_25.bit"
    if (model["status"] != "controlled-mmcm-clock-divider-verified"
            or model["held_out_bitstreams_sha256"]["divider1_25"] != digest(odd)):
        raise ValueError("The odd-divider control differs from its verified reference")
    base = read_stream(args.openxc7, part, calibration / "base.bit")
    if base != read_stream(args.openxc7, part, divider / "base.bit"):
        raise ValueError("The independent controls use different baseline frame images")
    paths = {name: calibration / f"{name}.bit" for name in CALIBRATION if name != "base"}
    paths["divider1_25"] = odd
    fields = {name: changes(base, read_stream(args.openxc7, part, path)) for name, path in paths.items()}
    expected = {}
    for case, sequence in MIXTURES.items():
        delta = {}
        for name in sequence:
            if delta.keys() & fields[name].keys():
                raise ValueError(f"The one-factor MMCM controls overlap in {case}")
            delta.update(fields[name])
        expected[case] = delta

    manifest = {**TOOL, "scope": "MMCM cascade, fine phase and startup attributes at MMCME2_ADV_X1Y0",
                "part_yaml_sha256": digest(part), "checkpoint_sha256": digest(divider / "reference.dcp"),
                "control_bitstreams_sha256": {name: digest(path) for name, path in paths.items()},
                "baseline_bitstream_sha256": digest(calibration / "base.bit"),
                "heldout_settings_sha256": digest(heldout / "controls.tsv"), "tcl_driver_sha256": digest(heldout / "sweep.tcl"),
                "control_deltas": {name: to_absolute(delta) for name, delta in fields.items()},
                "heldout_frame_deltas": {name: to_absolute(delta) for name, delta in expected.items()}}
    plan = args.run / "predictions.json"
    if args.phase == "predict":
        with plan.open("x") as output:
            output.write(json_text(manifest))
        return
    if json.loads(plan.read_text()) != manifest:
        raise ValueError("The saved MMCM control predictions changed")
    verify_table(heldout, mixtures)
    bitstreams = {}
    for case, predicted in expected.items():
        path = heldout / f"{case}.bit"
        delta = changes(base, read_stream(args.openxc7, part, path))
        if delta != predicted:
            raise ValueError(f"The complete MMCM frame changes differ in {case}")
        bitstreams[case] = digest(path)
    positions = set().union(*(fields[name].keys() for name in CALIBRATION if name != "base"))
    verification = {**manifest, "status": "controlled-mmcm-boolean-verified", "prediction_sha256": digest(plan),
                    "effective_settings_sha256": digest(heldout / "settings.tsv"), "heldout_bitstreams_sha256": bitstreams,
                    "positions": len(positions), "controlled_frame_masks": compact_masks(positions)}
    (args.run / "verification.json").write_text(json_text(verification))
    print(f"Verified {len(positions)} MMCM Boolean positions and {len(expected)} complete mixed frame deltas")


if __name__ == "__main__":
    main()
