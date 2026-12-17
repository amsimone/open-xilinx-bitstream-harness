#!/usr/bin/env python3
"""Validate changes from routed single-ended I/O standards and slew settings."""

import argparse
import csv
import json
from pathlib import Path

from compare_fasm_replay import route_counts
from lut_bank import PART, digest
from verify_lut_sweep import decode_bits
from verify_ram_reference import compact_masks
import xc7target


STANDARDS = ("LVCMOS33", "LVCMOS25", "LVCMOS18", "LVCMOS15", "LVCMOS12", "LVTTL")
PORTS = {"clk": "W5", "switch0": "V17", "switch1": "V16", "led": "U16"}
FAST = ("LVCMOS33", "LVCMOS25", "LVCMOS18")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("--essential-unmapped", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    cases = {name.lower(): (name, "SLOW") for name in STANDARDS}
    cases.update({name.lower() + "_fast": (name, "FAST") for name in FAST})
    expected = {(case, port): (pin, standard, "4", slew)
                for case, (standard, slew) in cases.items() for port, pin in PORTS.items()}
    settings = args.run / "io-standards.tsv"
    with settings.open() as source:
        measured = {(row["case"], row["port"]): (row["pin"], row["standard"], row["drive"], row["slew"])
                    for row in csv.DictReader(source, delimiter="\t")}
    if measured != expected:
        raise ValueError("The measured I/O controls differ from the test matrix")

    bitread = args.openxc7 / "bin/bitread"
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    bitstreams = {case: args.run / f"{case}.bit" for case in cases}
    images = {case: decode_bits(bitread, part, path) for case, path in bitstreams.items()}
    baseline = images["lvcmos33"]
    differences = {case: data ^ baseline for case, data in images.items()}
    slew = differences["lvcmos33_fast"]
    held_out = {}
    for standard in ("lvcmos25", "lvcmos18"):
        name = f"{standard}_fast"
        count = len(differences[standard] ^ slew ^ differences[name])
        if count:
            raise ValueError(f"The held-out case {name} differs from its predicted image at {count} bits")
        held_out[name] = "exact-decoded-frame-data-match"
    varied = set().union(*differences.values())
    if not varied or any(int(frame, 16) >> 23 != 0 for frame, _, _ in varied):
        raise ValueError("Expected nonempty I/O, clock or fabric frame differences")
    essential = set()
    if args.essential_unmapped:
        with args.essential_unmapped.open() as source:
            for row in csv.DictReader(source, delimiter="\t"):
                bits = int(row["essential_mask_without_role"], 16)
                essential.update((row["frame"], int(row["word"]), index)
                                 for index in range(32) if bits & (1 << index))
    signatures = []
    for frame, word, bit in sorted(varied):
        coord = frame, word, bit
        signatures.append({
            "position": f"{frame}_{word:03d}_{bit:02d}",
            "set_in": [case for case, data in images.items() if coord in data],
        })
    result = {
        "part": PART, "vivado": "2026.2", "vivado_build": "6713330",
        "scope": "Six single-ended I/O standards on fixed package pins, at drive strength 4",
        "status": "controlled-io-verified",
        "ports": PORTS, "settings": {case: list(value) for case, value in cases.items()},
        "positions": len(varied), "position_signatures": signatures,
        "controlled_frame_masks": compact_masks(varied),
        "formerly_unattributed_essential_positions_tested": len(essential & varied),
        "changed_positions_by_case": {case: len(values) for case, values in differences.items()},
        "held_out_results": held_out,
        "same_decoded_frames_as_lvcmos33": [case for case, values in differences.items()
                                          if case != "lvcmos33" and not values],
        "checkpoint_sha256": digest(args.checkpoint), "settings_sha256": digest(settings),
        "driver_sha256": digest(Path(__file__).with_name("io_standard_sweep.tcl")),
        "route_counts": route_counts(args.run / "route-status.rpt"),
        "frame_decoder_part_yaml_sha256": digest(part),
        "bitstreams_sha256": {case: digest(path) for case, path in bitstreams.items()},
    }
    if args.essential_unmapped:
        result["essential_unmapped_sha256"] = digest(args.essential_unmapped)
    (args.run / "io-standards-verification.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n"
    )
    print(f"Verified {len(varied)} I/O configuration positions and {len(held_out)} held-out combinations")


if __name__ == "__main__":
    main()
