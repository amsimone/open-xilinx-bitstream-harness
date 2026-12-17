#!/usr/bin/env python3
"""Verify how Vivado's essential-bit mask changes with the MMCM site."""

import argparse
import csv
import gzip
import json
from pathlib import Path

from audit_essential_bits import PART, digest, essential_file, frame_offsets, read_frames
import xc7target


WINDOW = {"lower": (0x0040151C, 0x0040151D), "upper": (0x0000151C, 0x0000151D)}
CASES = ("absent", *WINDOW)
WORDS = 48


def predictions(ledger, checkpoints):
    with gzip.open(ledger, "rt") as stream:
        pending = sum(int(row["essential_without_role"], 16).bit_count()
                      for row in csv.DictReader(stream, delimiter="\t")
                      if int(row["frame"], 16) in WINDOW["lower"] and int(row["word"]) < WORDS)
    return {
        "part": PART, "vivado_build": "6713330", "window_words": WORDS,
        "case_checkpoints_sha256": {name: digest(path) for name, path in zip(CASES, checkpoints, strict=True)},
        "frame_addresses": {site: [f"{frame:08x}" for frame in frames] for site, frames in WINDOW.items()},
        "pending_essential_in_preexisting_lower_window": pending,
        "expected_essential_flags": {case: {site: 2 * WORDS * 32 if site == case else 0 for site in WINDOW}
                                     for case in CASES},
    }


def verify(run, plan, openxc7):
    layout = xc7target.database(openxc7) / PART / "part.yaml"
    proofs = {}
    for name in CASES:
        path = run / f"{name}.bit"
        frames = read_frames(openxc7 / "bin/bitread", layout, path)
        _, content = essential_file(path.with_suffix(".ebc"))
        header, mask = essential_file(path.with_suffix(".ebd"))
        if header["Type"] != "essential" or len(content) != len(mask):
            raise ValueError(f"Unexpected content and mask layout for {name}")
        offsets = frame_offsets(frames, content)
        cases = {}
        for site, addresses in WINDOW.items():
            essential = sum(word.bit_count() for frame in addresses for word in mask[offsets[frame]:offsets[frame] + WORDS])
            if essential != plan["expected_essential_flags"][name][site]:
                raise ValueError(f"The essential mask differs from the predicted MMCM window in {name}/{site}")
            cases[site] = {"essential_flags": essential,
                           "configured_ones": sum(value.bit_count() for frame in addresses for value in frames[frame][:WORDS])}
        proofs[name] = {"cases": cases, "artifacts_sha256": {
            suffix: digest(path.with_suffix(f".{suffix}")) for suffix in ("bit", "ebc", "ebd")
        }}
    return {**plan, "status": "essential-mask-site-transfer-verified",
            "scope": "Vivado essential flags within two MMCM frame minors at either occupied site",
            "verification": proofs, "predictions_sha256": digest(run / "predictions.json")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("predict", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--device-positions", type=Path, required=True)
    parser.add_argument("--checkpoints", type=Path, nargs=3, required=True, metavar=("ABSENT", "LOWER", "UPPER"))
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    expected = predictions(args.device_positions, args.checkpoints)
    path = args.run / "predictions.json"
    if args.phase == "predict":
        with path.open("x") as output:
            output.write(json.dumps(expected, indent=2, sort_keys=True) + "\n")
        return
    if json.loads(path.read_text()) != expected:
        raise ValueError("The original essential mask predictions differ from the selected evidence")
    print(json.dumps(verify(args.run, expected, args.openxc7), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
