#!/usr/bin/env python3
"""Turn decoded single-setting sweeps into a controlled definitions record.

Each run must have passed decode_single_setting_sweep.py with no position shared between attributes and at
least two combined held-out cases, all predicted exactly. Every decoded position is recorded with the attribute
that changes it and the values that do so; the controlled frame masks cover exactly those positions.
"""

import argparse
import collections
import hashlib
import json
from pathlib import Path

PART = "xc7a35tcpg236-1"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("output", type=Path)
    parser.add_argument("runs", nargs="+", type=Path)
    parser.add_argument("--scope", required=True)
    parser.add_argument("--status", default="controlled-single-setting-sweep-verified")
    parser.add_argument("--min-heldout", type=int, default=2)
    args = parser.parse_args()
    positions, runs = {}, {}
    for run in args.runs:
        report = json.loads((run / "decoded.json").read_text())
        if report["shared"]:
            raise ValueError(f"{run} has positions shared between attributes")
        if len(report["heldout"]) < args.min_heldout:
            raise ValueError(f"{run} has {len(report['heldout'])} held-out cases")
        if any(check["mismatches"] or check["without_single_case"] for check in report["heldout"].values()):
            raise ValueError(f"{run} failed a held-out case")
        for position, entry in report["decoded"].items():
            if position in positions and positions[position]["attribute"] != entry["attribute"]:
                raise ValueError(f"{position} decodes differently in {run}")
            positions[position] = entry
        runs[str(run)] = {
            "settings_sha256": digest(run / "settings.tsv"),
            "decoded_sha256": digest(run / "decoded.json"),
            "bitstreams_sha256": {path.stem: digest(path) for path in sorted(run.glob("*.bit"))},
            "heldout": {case: check["settings"] for case, check in report["heldout"].items()},
            "decoded_positions": report["decoded_positions"],
            "skipped_cases": report["skipped_cases"],
        }
    masks = collections.defaultdict(lambda: collections.defaultdict(int))
    for position in positions:
        frame, word, bit = position.split("_")
        masks[frame][int(word)] |= 1 << int(bit)
    patterns = collections.defaultdict(list)
    for frame, words in masks.items():
        key = tuple(sorted((str(word), f"{mask:08x}") for word, mask in words.items()))
        patterns[key].append(frame)
    record = {
        "part": PART,
        "status": args.status,
        "scope": args.scope,
        "evidence_level": ("Single-setting sweeps of placed and routed Vivado designs; each position changes under "
                           "exactly one attribute, and combined held-out settings were predicted exactly"),
        "runs": runs,
        "positions": dict(sorted(positions.items())),
        "controlled_frame_masks": [
            {"frame_ranges": [{"first": frame, "frames": 1} for frame in sorted(frames)],
             "word_masks": dict(key)}
            for key, frames in sorted(patterns.items())
        ],
    }
    args.output.write_text(json.dumps(record, indent=1, sort_keys=True) + "\n")
    print(f"{len(positions)} positions in {len(masks)} frames")


if __name__ == "__main__":
    main()
