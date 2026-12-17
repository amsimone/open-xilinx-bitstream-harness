#!/usr/bin/env python3
"""Check MMCM compensation settings against a second buffered feedback design."""

import argparse
import csv
import json
from pathlib import Path

from compare_fasm_replay import coordinate, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, checked_bits, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


BIT = "0040151c_031_25"
CALIBRATION = {
    "base": "", "auto": "AUTO", "internal": "INTERNAL", "zhold": "ZHOLD",
    "external": "EXTERNAL", "bufin": "BUF_IN", "zero_hold": "Z_ZHOLD",
}
MODES = {"zhold": "ZHOLD", "external": "EXTERNAL", "bufin": "BUF_IN"}
HELDOUT = {"zh_holdout": "zhold", "ex_holdout": "external", "bi_holdout": "bufin"}


def matrix_table(cases):
    return {case: f"COMPENSATION {mode}" if mode else "" for case, mode in cases.items()}


def matrix_text(cases):
    return "".join(f"{case}\t{value}\n" for case, value in cases.items())


def check_settings(directory, matrix, rejected=()):
    if (directory / "controls.tsv").read_text() != matrix_text(matrix):
        raise ValueError(f"The compensation case matrix changed in {directory}")
    with (directory / "settings.tsv").open() as stream:
        measured = list(csv.DictReader(stream, delimiter="\t"))
    expected = [{"case": name, "settings": setting, "status": "rejected" if name in rejected else "generated"}
                for name, setting in matrix.items()]
    if measured != expected:
        raise ValueError(f"The compensation settings or their results differ in {directory}")


def open_source():
    source = Path(__file__).with_name("idelay_variable_probe.v").read_text()
    source = source.replace('    MMCME2_BASE #(\n', '    MMCME2_ADV #(\n        .COMPENSATION("ZHOLD"),\n')
    return source.replace("        .CLKIN1(osc),", "        .CLKIN2(1'b0), .CLKINSEL(1'b1),\n        .CLKIN1(osc),")


def verify_open(args, part):
    definition = args.run / "verification.json"
    record = json.loads(definition.read_text())
    ref = args.run / "zh_holdout.bit"
    if (record["status"] != "controlled-mmcm-compensation-verified"
            or digest(ref) != record["heldout_bitstreams_sha256"]["zh_holdout"]
            or digest(part) != record["part_yaml_sha256"]):
        raise ValueError("The held-out ZHOLD bitstream or part data differs")
    native = read_stream(args.openxc7, part, ref)
    bitstream = args.build / "design.bit"
    result = read_stream(args.openxc7, part, bitstream)
    wanted = {coordinate(coord): 1 - value for coord, value in record["whole_frame_changes"]["ex_holdout"].items()}
    checked_bits(native, wanted, "Vivado buffered ZHOLD")
    checked_bits(result, wanted, "OpenXC7 buffered ZHOLD")
    if args.before is not None:
        before = read_stream(args.openxc7, part, args.before)
        if changes(before, result) != wanted:
            raise ValueError("The complete OpenXC7 compensation change differs from the measured six positions")
    payload = args.encoder / "project.bin"
    ledger = args.build / "feature-ledger.tsv"
    encoder_hashes = {Path(path).name: sha for sha, path in
                      (line.split(maxsplit=1) for line in (args.encoder / "artifacts.sha256").read_text().splitlines())}
    if (digest(payload) != digest(args.encoder / "reference.bin")
            or encoder_hashes["project.bin"] != digest(payload)
            or encoder_hashes["feature-ledger.tsv"] != digest(ledger)):
        raise ValueError("The Rust payload and current open compensation ledger differ")
    manifest = args.build / "mmcm-compensation-artix7/overlay.json"
    if (json.loads(manifest.read_text())["definition_sha256"] != digest(definition)
            or (args.build / "source.v").read_text() != open_source()):
        raise ValueError("The open build uses different compensation inputs")
    report = {**TOOL, "hardware": "pending", "status": "absolute-mmcm-compensation-and-rust-payload-matched",
              "definition_sha256": digest(definition), "vivado_bitstream_sha256": digest(ref),
              "open_bitstream_sha256": digest(bitstream), "overlay_manifest_sha256": digest(manifest),
              "feature_ledger_sha256": digest(ledger), "encoder_payload_sha256": digest(payload),
              "positions_checked": len(wanted), "absolute_field_values": to_absolute(wanted),
              "routed_sha256": digest(args.build / "routed.json"), "source_sha256": digest(args.build / "source.v")}
    if args.before is not None:
        report.update(initial_open_bitstream_sha256=digest(args.before), complete_open_frame_change=to_absolute(wanted))
    (args.build / "mmcm-compensation-assembly.json").write_text(json_text(report))
    print(f"OpenXC7 matched {len(wanted)} Vivado buffered ZHOLD fields")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "predict", "verify", "prepare-open", "verify-open"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--calibration", type=Path)
    parser.add_argument("--reference", type=Path, help="routed second design with BUFG feedback")
    parser.add_argument("--build", type=Path)
    parser.add_argument("--encoder", type=Path)
    parser.add_argument("--before", type=Path, help="open bitstream assembled without the compensation correction")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    cal_table = matrix_table(CALIBRATION)
    held_table = matrix_table({"base": "", **{case: MODES[field] for case, field in HELDOUT.items()}})
    if args.phase == "prepare-open":
        args.run.mkdir()
        (args.run / "probe.v").write_text(open_source())
        return
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    if args.phase == "verify-open":
        if args.build is None or args.encoder is None:
            parser.error("the OpenXC7 comparison requires --build and --encoder")
        verify_open(args, part)
        return
    if args.phase == "prepare":
        args.run.mkdir()
        for name, table in (("calibration", cal_table), ("heldout", held_table)):
            path = args.run / name
            path.mkdir()
            (path / "controls.tsv").write_text(matrix_text(table))
        return
    if args.calibration is None or args.reference is None:
        parser.error("prediction and verification require --calibration and --reference")
    rejected = ("auto", "internal", "zero_hold")
    check_settings(args.calibration, cal_table, rejected)
    paths = {name: args.calibration / f"{name}.bit" for name in ("base", *MODES)}
    controls = {name: read_stream(args.openxc7, part, path) for name, path in paths.items()}
    base = controls["base"]
    deltas = {mode: changes(base, controls[mode]) for mode in MODES}
    if (deltas["zhold"] or deltas["external"] != deltas["bufin"]
            or len(deltas["external"]) != 6 or deltas["external"].get(coordinate(BIT)) != 0):
        raise ValueError("The buffered MMCM calibration differs from the measured compensation transition")
    if (args.run / "controls.tsv").read_text() != matrix_text(held_table):
        raise ValueError("The held-out compensation matrix changed")
    plan = {
        "part": PART, "checkpoint_sha256": digest(args.reference / "reference.dcp"),
        "basis_sha256": {case: digest(path) for case, path in paths.items()},
        "reference_settings_sha256": digest(args.run / "controls.tsv"),
        "whole_frame_changes": {case: to_absolute(deltas[mode]) for case, mode in HELDOUT.items()},
    }
    prediction = args.run / "predictions.json"
    if args.phase == "predict":
        with prediction.open("x") as stream:
            stream.write(json_text(plan))
        return
    if plan != json.loads(prediction.read_text()):
        raise ValueError("The prospective compensation predictions changed")
    check_settings(args.run, held_table)
    held_paths = {case: args.run / f"{case}.bit" for case in held_table}
    held = {case: read_stream(args.openxc7, part, path) for case, path in held_paths.items()}
    held_base = held["base"]
    if held_base != read_stream(args.openxc7, part, args.reference / "reference.bit"):
        raise ValueError("The held-out compensation baseline changed its frame image")
    mask = set()
    for case, mode in HELDOUT.items():
        observed = changes(held_base, held[case])
        if observed != deltas[mode]:
            raise ValueError(f"The complete compensation change differs at {case}")
        mask.update(observed)
    report = {
        **TOOL, **plan, "status": "controlled-mmcm-compensation-verified",
        "scope": "MMCME2_ADV_X1Y0 with BUFG in the feedback loop",
        "verified_coordinate": BIT, "value_by_mode": {"ZHOLD": 1, "EXTERNAL": 0, "BUF_IN": 0},
        "rejected_controls": list(rejected), "positions": len(mask), "controlled_frame_masks": compact_masks(mask),
        "prediction_sha256": digest(prediction), "part_yaml_sha256": digest(part),
        "driver_sha256": digest(Path(__file__).with_name("mmcm_controls_sweep.tcl")),
        "heldout_route_counts": route_counts(args.reference / "route-status.rpt"),
        "heldout_bitstreams_sha256": {case: digest(path) for case, path in held_paths.items()},
        "verification": "exact-decoded-frame-data-match",
    }
    (args.run / "verification.json").write_text(json_text(report))
    print(f"Verified three MMCM compensation cases and {len(mask)} controlled frame positions")


if __name__ == "__main__":
    main()
