#!/usr/bin/env python3
"""Verify sealed PHASER input-primitive setting predictions on two sites."""

import argparse
import csv
import json
from pathlib import Path

from compare_fasm_replay import coordinate, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


def verify(run, sources, pilot, toolchain):
    predictions = run / "predictions.json"
    plan = json.loads(predictions.read_text())
    catalog = plan["pilot_signed_fields"]
    expected_pilot = set(catalog) | {"base"}
    if plan["part"] != PART or set(plan["pilot_native_bitstreams_sha256"]) != expected_pilot:
        raise ValueError("The sealed PHASER pilot evidence is incomplete")
    part = xc7target.database(toolchain) / PART / "part.yaml"
    checked_pilot = {}
    pilot_base = read_stream(toolchain, part, pilot / "base.bit")
    for case, expected in {"base": {}, **catalog}.items():
        path = pilot / f"{case}.bit"
        sha256 = digest(path)
        if sha256 != plan["pilot_native_bitstreams_sha256"][case]:
            raise ValueError(f"The PHASER pilot image changed at {case}")
        actual = to_absolute(changes(pilot_base, read_stream(toolchain, part, path)))
        if actual != expected:
            raise ValueError(f"The pilot frame changes differ at {case}")
        checked_pilot[case] = sha256

    transfer, covered = {}, set()
    for site, path in zip(("1", "0"), sources, strict=True):
        variant = plan["variants"][site]
        folder = run / f"source-{site}"
        image = path / "reference.bit"
        matrix, effective = (folder / name for name in ("controls.tsv", "settings.tsv"))
        if digest(matrix) != variant["controls_sha256"] or matrix.read_bytes() != effective.read_bytes():
            raise ValueError(f"The effective PHASER settings differ at source {site}")
        if digest(image) != variant["reference_sha256"]:
            raise ValueError(f"The PHASER reference image changed at source {site}")
        base = read_stream(toolchain, part, image)
        by_case = variant["predicted_signed_changes"]
        cases = {}
        with matrix.open() as stream:
            settings = list(csv.DictReader(stream, delimiter="\t"))
        labels = {row["case"] for row in settings}
        if labels != by_case.keys() or len(settings) != len(labels):
            raise ValueError(f"Unexpected PHASER cases at source {site}")
        for row in settings:
            label = row["case"]
            if row["site"] != f"PHASER_IN_PHY_X1Y{site}":
                raise ValueError(f"Unexpected PHASER placement at source {site}")
            bitstream = folder / f"{label}.bit"
            predicted = by_case[label]
            actual = changes(base, read_stream(toolchain, part, bitstream))
            if to_absolute(actual) != predicted:
                raise ValueError(f"Unexpected signed PHASER changes at source {site}, case {label}: {to_absolute(actual)}")
            cases[label] = {"settings": row, "bitstream_sha256": digest(bitstream), "complete_signed_delta": predicted}
            covered.update(actual)
        independently_covered = {coord for case in by_case.values() for coord in case}
        expected = {coordinate(coord) for fields in catalog.values() for coord in fields}
        expected_relative = {(frame, word + 7 * (int(site) - 1), bit) for frame, word, bit in expected}
        if set(map(coordinate, independently_covered)) != expected_relative:
            raise ValueError(f"Missing held-out PHASER field evidence at source {site}")
        transfer[site] = {"cases": cases, "route_counts": route_counts(path / "route-status.rpt"),
                          "reference_bitstream_sha256": variant["reference_sha256"],
                          "checkpoint_sha256": digest(path / "reference.dcp"), "controls_sha256": digest(matrix)}
    return {**TOOL, "status": "controlled-phaser-parameters-transferred",
            "scope": "Fixed-route PHASER_IN_PHY parameters at two lower-region sites",
            "positions": len(covered), "controlled_frame_masks": compact_masks(covered), "pilot_fields": catalog,
            "pilot_bitstreams_sha256": checked_pilot, "verified_sites": transfer,
            "verifier_sha256": digest(Path(__file__)), "predictions_sha256": digest(predictions),
            "native_sweep_driver_sha256": digest(Path(__file__).with_name("sweep_hardblock_attributes.tcl"))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("pilot", type=Path)
    parser.add_argument("references", type=Path, nargs=2, metavar="REFERENCE_DIRECTORY")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    print(json_text(verify(args.run, args.references, args.pilot, args.openxc7)), end="")


if __name__ == "__main__":
    main()
