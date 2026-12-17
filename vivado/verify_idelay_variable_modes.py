#!/usr/bin/env python3
"""Predict and verify dynamic IDELAY mode settings at the Basys 3 switch inputs."""

import argparse
import csv
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import coordinate
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, checked_bits, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


TILE = "LIOI3_X0Y11"
PINS = {"IDELAY_X0Y11": "V17", "IDELAY_X0Y12": "V16"}
HALF_FOR_SITE = {"IDELAY_X0Y11": 1, "IDELAY_X0Y12": 0}
PROPERTIES = ("IDELAY_TYPE", "PIPE_SEL", "CINVCTRL_SEL", "HIGH_PERFORMANCE_MODE", "SIGNAL_PATTERN")
DEFAULTS = ("VAR_LOAD_PIPE", "TRUE", "TRUE", "FALSE", "DATA")
CALIBRATION = {"base": DEFAULTS, "ordinary_load": ("VAR_LOAD", "FALSE", *DEFAULTS[2:]),
               "variable": ("VARIABLE", "FALSE", *DEFAULTS[2:]),
               "no_cinv": (*DEFAULTS[:2], "FALSE", *DEFAULTS[3:]),
               "performance": (*DEFAULTS[:3], "TRUE", DEFAULTS[4]),
               "clock_signal": (*DEFAULTS[:4], "CLOCK")}
MATRICES = {
    "heldouts.tsv": {
        "mix_first": (("VAR_LOAD", "FALSE", "TRUE", "TRUE", "CLOCK"),
                      ("VARIABLE", "FALSE", "FALSE", "FALSE", "DATA")),
        "mix_second": (("VARIABLE", "FALSE", "FALSE", "TRUE", "DATA"),
                       ("VAR_LOAD", "FALSE", "TRUE", "FALSE", "CLOCK")),
    },
    "alternate.tsv": {
        "cross_selector": (("VAR_LOAD_PIPE", "FALSE", "TRUE", "FALSE", "DATA"),
                           ("VAR_LOAD", "TRUE", "TRUE", "FALSE", "DATA")),
    },
}


def matrix_text(cases):
    rows = [("case", "site", *PROPERTIES)]
    rows.extend((case, site, *settings) for case, cells in cases.items()
                for site, settings in zip(PINS, cells, strict=True))
    return "".join("\t".join(row) + "\n" for row in rows)


def verify_calibration_settings(run):
    with (run / "settings.tsv").open() as source:
        settings = list(csv.reader(source, delimiter="\t"))
    expected = [("case", *PROPERTIES, "result")]
    expected.extend((case, *values, "generated") for case, values in CALIBRATION.items())
    if settings != [list(row) for row in expected]:
        raise ValueError("The effective IDELAY calibration settings differ from the fixture")


def assign_half(coord, window):
    minor = int(coord[0], 16) - window.base_address
    offset = coord[1] - window.offset
    if not (0 <= minor < window.frames and 0 <= offset < window.words):
        raise ValueError(f"IDELAY calibration changed frame data outside {TILE}: {coord}")
    return int(offset < 2)


def expected_changes(cells, fields, window):
    result = {}
    for site, (mode, pipe, cinv, performance, signal) in zip(PINS, cells, strict=True):
        controls = []
        if mode == "VARIABLE":
            controls.append("mode_type")
        if pipe == "FALSE":
            controls.append("ordinary_load")
        if cinv == "FALSE":
            controls.append("no_cinv")
        if performance == "TRUE":
            controls.append("performance")
        if signal == "CLOCK":
            controls.append("clock_signal")
        for control in controls:
            result.update({coord: value for coord, value in fields[control].items()
                           if assign_half(coord, window) == HALF_FOR_SITE[site]})
    return result


def alias_assignments(database, base, ordinary):
    segbits = database.get_tile_segbits("LIOI3")
    info = database.grid().gridinfo_at_tilename(TILE)
    assignments = {}
    for half in range(2):
        name = f"LIOI3.IDELAY_Y{half}.IDELAY_TYPE_VAR_LOAD"
        local_bits = segbits.segbits[BlockType.CLB_IO_CLK][name]
        if len(local_bits) != 2:
            raise ValueError(f"Expected two type selection bits in {name}")
        absolute = {(f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32): bit.isset
                    for _, bit in segbits.feature_to_bits(info.bits, name)}
        checked_bits(base, absolute, name + " in VAR_LOAD_PIPE")
        checked_bits(ordinary, absolute, name + " in VAR_LOAD")
        assignments[f"{name}_PIPE"] = {
            "equivalent_type_feature": name,
            "signed_type_bits": [f"{'' if bit.isset else '!'}{bit.word_column:02d}_{bit.word_bit:02d}"
                                 for bit in local_bits],
        }
    return assignments


def verify_open(args, part):
    verification = args.run / "verification.json"
    record = json.loads(verification.read_text())
    native = args.calibration / "base.bit"
    if (record["status"] != "controlled-idelay-variable-modes-verified"
            or record["control_bitstreams_sha256"]["base"] != digest(native)
            or record["part_yaml_sha256"] != digest(part)):
        raise ValueError("The native bitstream differs from the verified delay control")
    baseline = read_stream(args.openxc7, part, native)
    open_stream = args.build / "design.bit"
    open_bits = read_stream(args.openxc7, part, open_stream)
    scope = {coordinate(coord) for delta in record["one_factor_frame_changes"].values() for coord in delta}
    expected = {coord: int(coord in baseline) for coord in scope}
    checked_bits(open_bits, expected, "OpenXC7 IDELAY dynamic controls")
    if args.encoder is not None:
        ledger = json.loads((args.build / "build-ledger.json").read_text())
        if (ledger["artifacts_sha256"]["design.bit"] != digest(open_stream)
                or ledger["features"]["missing_mapping"]
                or ledger["frame_audit"]["set_bits_without_direct_attribution"]):
            raise ValueError("The open build ledger did not explain every set frame bit")
        payload = args.encoder / "project.bin"
        if digest(payload) != digest(args.encoder / "reference.bin"):
            raise ValueError("Rust and OpenXC7 produced different encoder payloads")
        encoder_ledger = args.build / "feature-ledger.tsv"
        artifact_hashes = {Path(path).name: sha for sha, path in
                           (line.split(maxsplit=1) for line in (args.encoder / "artifacts.sha256").read_text().splitlines())}
        if artifact_hashes["feature-ledger.tsv"] != digest(encoder_ledger) or artifact_hashes["project.bin"] != digest(payload):
            raise ValueError("The verified encoder payload and the current open build ledger differ")
        report = {
            **TOOL, "hardware": "pending", "statuses": ["vivado-field-matched", "openxc7-encoder-payload-byte-exact"],
            "model_sha256": digest(verification), "vivado_bitstream_sha256": digest(native),
            "open_bitstream_sha256": digest(open_stream), "positions_checked": len(expected),
            "absolute_field_values": to_absolute(expected), "encoder_payload_sha256": digest(payload),
            "feature_ledger_sha256": digest(encoder_ledger),
            "overlay_manifest_sha256": ledger["build"]["idelay_pipeline_overlay"],
            "source_sha256": digest(args.build / "source.v"), "constraints_sha256": digest(args.build / "constraints.xdc"),
        }
        (args.build / "idelay-assembly-verification.json").write_text(json_text(report))
    print(f"OpenXC7 matched {len(expected)} Vivado dynamic IDELAY frame positions")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "predict", "verify", "verify-open"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--calibration", type=Path)
    parser.add_argument("--build", type=Path)
    parser.add_argument("--encoder", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    fixture = Path(__file__).parent
    if args.phase == "prepare":
        args.run.mkdir()
        (args.run / "heldout").mkdir()
        (args.run / "alternate").mkdir()
        for name, cases in MATRICES.items():
            (args.run / name).write_text(matrix_text(cases))
        return
    if args.calibration is None:
        parser.error("The verification requires --calibration")
    db_root = xc7target.database(args.openxc7)
    part = db_root / PART / "part.yaml"
    if args.phase == "verify-open":
        if args.build is None:
            parser.error("The OpenXC7 check requires --build")
        verify_open(args, part)
        return

    calibration = args.calibration
    verify_calibration_settings(calibration)
    database = Database(str(db_root), PART)
    window = database.grid().gridinfo_at_tilename(TILE).bits[BlockType.CLB_IO_CLK]
    streams = {name: read_stream(args.openxc7, part, calibration / f"{name}.bit") for name in CALIBRATION}
    base = streams["base"]
    if base != read_stream(args.openxc7, part, calibration / "reference.bit"):
        raise ValueError("The calibration baseline differs from its routed reference")
    deltas = {name: changes(base, bits) for name, bits in streams.items() if name != "base"}
    loading, variable = deltas["ordinary_load"], deltas["variable"]
    if loading.items() - variable.items():
        raise ValueError("Variable mode and ordinary load disagree on the pipe selection")
    fields = {**deltas, "mode_type": {coord: value for coord, value in variable.items() if coord not in loading}}
    mask = set()
    for name in ("ordinary_load", "mode_type", "no_cinv", "performance", "clock_signal"):
        expected_halves = [] if name == "clock_signal" else [0, 1]
        if sorted(assign_half(coord, window) for coord in fields[name]) != expected_halves or mask & fields[name].keys():
            raise ValueError(f"Unexpected IDELAY control plane for {name}")
        mask.update(fields[name])

    expected = {}
    for name, cases in MATRICES.items():
        if (args.run / name).read_text() != matrix_text(cases):
            raise ValueError(f"The prospective IDELAY settings changed in {name}")
        expected.update({case: expected_changes(cells, fields, window) for case, cells in cases.items()})
    prediction = {
        **TOOL, "scope": "Two fixed input-delay elements using the dedicated pad path with dynamic delay controls",
        "part_yaml_sha256": digest(part), "checkpoint_sha256": digest(calibration / "reference.dcp"),
        "source_sha256": digest(fixture / "idelay_variable_probe.v"),
        "driver_sha256": digest(fixture / "sweep_hardblock_attributes.tcl"),
        "control_bitstreams_sha256": {name: digest(calibration / f"{name}.bit") for name in CALIBRATION},
        "heldout_matrices_sha256": {name: digest(args.run / name) for name in MATRICES},
        "pin_by_site": PINS, "tile": TILE,
        "one_factor_frame_changes": {name: to_absolute(delta) for name, delta in deltas.items()},
        "heldout_frame_changes": {name: to_absolute(expected[name]) for name in MATRICES["heldouts.tsv"]},
        "selector_cross_check_frame_changes": to_absolute(expected["cross_selector"]),
    }
    plan = args.run / "predictions.json"
    if args.phase == "predict":
        with plan.open("x") as output:
            output.write(json_text(prediction))
        return
    if prediction != json.loads(plan.read_text()):
        raise ValueError("The prospective IDELAY predictions changed")
    verified_hashes = {}
    for suffix, name in (("heldout", "heldouts.tsv"), ("alternate", "alternate.tsv")):
        directory = args.run / suffix
        if (directory / "settings.tsv").read_text() != matrix_text(MATRICES[name]):
            raise ValueError(f"The native IDELAY properties differ in {suffix}")
        for case in MATRICES[name]:
            stream = directory / f"{case}.bit"
            observed = changes(base, read_stream(args.openxc7, part, stream))
            if observed != expected[case]:
                raise ValueError(f"{case} differs at {len(observed.items() ^ expected[case].items())} positions")
            verified_hashes[case] = digest(stream)
    report = {**prediction, "status": "controlled-idelay-variable-modes-verified", "positions": len(mask),
              "verification": "exact-decoded-frame-data-match", "prediction_sha256": digest(plan),
              "sweep_driver_sha256": digest(fixture / "idelay_variable_sweep.tcl"),
              "heldout_bitstreams_sha256": verified_hashes, "controlled_frame_masks": compact_masks(mask),
              "pipeline_type_aliases": alias_assignments(database, base, streams["ordinary_load"])}
    (args.run / "verification.json").write_text(json_text(report))
    print(f"Verified {len(verified_hashes)} native IDELAY cases at {len(mask)} controlled positions")


if __name__ == "__main__":
    main()
