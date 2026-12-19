#!/usr/bin/env python3
"""Turn decoded hard-block attribute-bit sweeps into a controlled definitions record.

Each run must have passed decode_hardblock_bit_code.py with every held-out case matching exactly and no
unresolved positions. Every decoded position is recorded with the attribute bit that drives it, and the
controlled frame masks cover exactly those positions.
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
    args = parser.parse_args()
    positions, runs = {}, {}
    for run in args.runs:
        report = json.loads((run / "decoded.json").read_text())
        if report["unresolved_positions"] or any(check["mismatches_in_decoded_positions"]
                                                 or check["changes_outside_decoded_positions"]
                                                 for check in report["heldout"].values()):
            raise ValueError(f"{run} did not decode cleanly")
        if len(report["heldout"]) < 2:
            raise ValueError(f"{run} has too few held-out cases")
        for position, (cell, prop, bit, default, base_set) in report["decoded"].items():
            if position in positions and positions[position][:3] != [cell, prop, bit]:
                raise ValueError(f"{position} decodes differently in {run}")
            positions[position] = [cell, prop, bit, default, base_set]
        runs[str(run)] = {
            "settings_sha256": digest(run / "settings.tsv"),
            "decoded_sha256": digest(run / "decoded.json"),
            "bitstreams_sha256": {path.stem: digest(path) for path in sorted(run.glob("*.bit"))},
            "heldout": {case: check["flipped_bits"] for case, check in report["heldout"].items()},
            "decoded_positions": report["decoded_positions"],
            "attribute_bits": report["attribute_bits"],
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
        "status": "controlled-hardblock-attribute-bits-verified",
        "scope": args.scope,
        "evidence_level": ("Coded attribute-bit sweeps of placed and routed Vivado designs; every position follows "
                           "exactly one attribute bit, and random held-out settings matched exactly"),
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
