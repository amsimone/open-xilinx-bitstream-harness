#!/usr/bin/env python3
"""Rank routed builds by candidate additions to the verified device ledger."""

import argparse
import csv
import gzip
from hashlib import file_digest
import json
from pathlib import Path

from prjxray_corrections import PART, digest


def build_positions(run):
    summary = json.loads((run / "build-ledger.json").read_text())
    if summary["build"]["part"] != PART:
        raise ValueError(f"Unexpected build part in {run}")
    bitstream = run / "design.bit"
    bitstream_hash = digest(bitstream)
    if summary["artifacts_sha256"][bitstream.name] != bitstream_hash:
        raise ValueError(f"The bitstream differs from its build ledger in {run}")
    path = run / "feature-ledger.tsv"
    positions = set()
    with path.open() as source:
        for row in csv.DictReader(source, delimiter="\t"):
            for field in filter(None, row["frame_bits"].split(";")):
                coordinate, _ = field.split("=")
                frame, word, bit = coordinate.split("_")
                positions.add((frame, int(word), int(bit)))
    return {"build": str(run), "bitstream_sha256": bitstream_hash,
            "feature_ledger_sha256": digest(path), "seed": int(summary["build"]["seed"])}, positions


def verified_masks(path, positions):
    words = {coord[:2] for coord in positions}
    masks = {}
    with gzip.open(path, "rt") as source:
        for row in csv.DictReader(source, delimiter="\t"):
            key = row["frame"], int(row["word"])
            if key in words:
                masks[key] = (int(row["controlled"], 16) | int(row["vivado_corroborated"], 16),
                              int(row["essential_without_role"], 16))
    if masks.keys() != words:
        raise ValueError("Some build positions are outside the device ledger")
    return masks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("device_positions", type=Path)
    parser.add_argument("builds", nargs="+", type=Path)
    args = parser.parse_args()
    builds = [build_positions(run) for run in args.builds]
    masks = verified_masks(args.device_positions, set().union(*(fields for _, fields in builds)))
    candidates = []
    for report, fields in builds:
        unchecked = set()
        essential = set()
        for frame, word, bit in fields:
            accepted, pending = masks[frame, word]
            flag = 1 << bit
            if not accepted & flag:
                unchecked.add((frame, word, bit))
            if pending & flag:
                essential.add((frame, word, bit))
        candidates.append((report, unchecked, essential))
    ordered = []
    covered = set()
    while candidates:
        report, unchecked, essential = max(candidates, key=lambda item: (len(item[2] - covered), len(item[1] - covered)))
        ordered.append({**report, "unchecked_positions": len(unchecked),
                        "essential_positions": len(essential), "additional_candidates": len(unchecked - covered)})
        covered.update(unchecked)
        candidates.remove((report, unchecked, essential))
    with gzip.open(args.device_positions, "rb") as source:
        ledger_sha256 = file_digest(source, "sha256").hexdigest()
    print(json.dumps({"part": PART, "device_positions_sha256": ledger_sha256,
                      "builds": ordered, "unique_candidate_positions": len(covered)}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
