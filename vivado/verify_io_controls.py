#!/usr/bin/env python3
"""Account for bits varied by the physical Basys 3 I/O controls."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path

from compare_fasm_replay import route_counts
from verify_lut_sweep import decode_bits
from verify_ram_reference import compact_masks
import xc7target


PART = xc7target.PART
SETTINGS = {
    "baseline": ("12", "SLOW", "NONE"),
    "drive4": ("4", "SLOW", "NONE"),
    "drive8": ("8", "SLOW", "NONE"),
    "drive16": ("16", "SLOW", "NONE"),
    "fast": ("12", "FAST", "NONE"),
    "pullup": ("12", "SLOW", "PULLUP"),
    "pulldown": ("12", "SLOW", "PULLDOWN"),
    "held_out": ("8", "FAST", "PULLUP"),
}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("--essential-unmapped", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    settings_file = args.run / "io-cases.tsv"
    with settings_file.open() as source:
        settings = {row["case"]: (row["drive"], row["slew"], row["pull"],
                                 row["output_pin"], row["input_pin"])
                    for row in csv.DictReader(source, delimiter="\t")}
    if settings != {case: (*values, "U16", "V17") for case, values in SETTINGS.items()}:
        raise ValueError("Measurements do not match the nominated physical I/O cases")
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    bitread = args.openxc7 / "bin/bitread"
    bitstreams = {case: args.run / f"{case}.bit" for case in SETTINGS}
    baseline = decode_bits(bitread, part, bitstreams["baseline"])
    parts = {case: baseline ^ decode_bits(bitread, part, path)
             for case, path in bitstreams.items() if case != "baseline"}
    independent = parts["drive8"] ^ parts["fast"] ^ parts["pullup"]
    mismatch = independent ^ parts["held_out"]
    if mismatch:
        raise ValueError(f"The held-out setting differs at {len(mismatch)} frame positions")
    changed = set().union(*(positions for case, positions in parts.items() if case != "held_out"))
    if not all(parts.values()):
        raise ValueError("One controlled I/O setting did not change any frame data")
    observed = []
    for coord in sorted(changed):
        frame, word, bit = coord
        observed.append({
            "position": f"{frame}_{word:03d}_{bit:02d}",
            "baseline": int(coord in baseline),
            "changes_in": [case for case in parts if coord in parts[case]],
        })
    unresolved = set()
    if args.essential_unmapped:
        with args.essential_unmapped.open() as source:
            for row in csv.DictReader(source, delimiter="\t"):
                mask = int(row["essential_mask_without_role"], 16)
                for bit in range(32):
                    if mask & (1 << bit):
                        unresolved.add((row["frame"], int(row["word"]), bit))
    test = {
        "part": PART, "vivado": "2026.2", "vivado_build": "6713330",
        "status": "controlled-io-verified",
        "scope": "LVCMOS33 drive and slew at U16, and pull control at V17, with routes fixed",
        "checkpoint_sha256": digest(args.checkpoint),
        "settings_sha256": digest(settings_file),
        "driver_sha256": digest(Path(__file__).with_name("io_controls.tcl")),
        "bitstreams_sha256": {case: digest(path) for case, path in bitstreams.items()},
        "route_counts": route_counts(args.run / "route-status.rpt"),
        "held_out_result": "exact-decoded-frame-data-match",
        "settings": SETTINGS,
        "changed_positions": observed,
        "controlled_frame_masks": compact_masks(changed),
        "formerly_unattributed_essential_positions_tested": len(changed & unresolved),
    }
    if args.essential_unmapped:
        test["essential_unmapped_sha256"] = digest(args.essential_unmapped)
    (args.run / "io-controls-verification.json").write_text(
        json.dumps(test, indent=2, sort_keys=True) + "\n"
    )
    print(f"Verified {len(changed)} I/O positions, including {len(changed & unresolved)} essential gaps")


if __name__ == "__main__":
    main()
