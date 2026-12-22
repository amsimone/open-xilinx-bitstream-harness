#!/usr/bin/env python3
"""Turn decoded I/O standard or uniform hard-block sweeps into a controlled definitions record.

Each run must have passed decode_io_standard_sweep.py or decode_uniform_sweep.py with every case consistent
across its tile groups and no change outside the tile windows. Every changed position is recorded with the cases that change it; the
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
    parser.add_argument("--status", default="controlled-io-standard-sweep-verified")
    parser.add_argument("--evidence", default=("I/O standard sweeps of placed and routed Vivado designs on every "
                                               "bonded pin; each case changed the same tile-relative positions in "
                                               "every I/O tile used the same way"))
    args = parser.parse_args()
    positions, runs = collections.defaultdict(list), {}
    for run in args.runs:
        report = json.loads((run / "decoded.json").read_text())
        if report["failed_cases"] or report["outside_windows"]:
            raise ValueError(f"{run} did not decode cleanly")
        for position, cases in report["decoded"].items():
            positions[position] += [f"{run.parent.name}/{case}" for case in cases]
        runs[str(run)] = {
            "settings_sha256": digest(run / "settings.tsv"),
            "decoded_sha256": digest(run / "decoded.json"),
            "bitstreams_sha256": {path.stem: digest(path) for path in sorted(run.glob("*.bit"))},
            "cases": report["cases"],
            "decoded_positions": report["decoded_positions"],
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
        "evidence_level": args.evidence,
        "runs": runs,
        "positions": {position: sorted(cases) for position, cases in sorted(positions.items())},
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
