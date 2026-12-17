#!/usr/bin/env python3
"""Verify fixed-route input serializer controls on V16 and V17."""

import argparse
import csv
import json
from pathlib import Path

from compare_fasm_replay import position, route_counts
from lut_bank import PART, digest
from verify_lut_sweep import decode_bits
from verify_ram_reference import compact_masks
import xc7target


SITES = {"V16": "ILOGIC_X0Y12", "V17": "ILOGIC_X0Y11"}
WORDS = {"V16": {24, 25}, "V17": {22, 23}}
CASES = {f"{kind.lower()}_q{index}": (f"{kind}_Q{index}", "1")
         for kind in ("INIT", "SRVAL") for index in range(1, 5)}
CASES.update(num_ce=("NUM_CE", "1"), dyn_clk=("DYN_CLK_INV_EN", "TRUE"),
             dyn_clkdiv=("DYN_CLKDIV_INV_EN", "TRUE"))
HELD_OUT = {
    "V17": ("init_q1", "init_q4", "srval_q2", "srval_q3", "num_ce", "dyn_clk"),
    "V16": ("init_q2", "init_q3", "srval_q1", "srval_q4", "dyn_clkdiv"),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--essential-unmapped", type=Path, required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    run = args.run
    settings = run / "cases.tsv"
    expected = [("baseline", [], list(SITES.values()))]
    expected.extend((case, list(value), list(SITES.values())) for case, value in CASES.items())
    expected.extend((f"held_{pin.lower()}", [value for case in cases for value in CASES[case]], [SITES[pin]])
                    for pin, cases in HELD_OUT.items())
    with settings.open() as source:
        measured = [(row["case"], row["attribute"].split(), row["site"].split())
                    for row in csv.DictReader(source, delimiter="\t") if row["outcome"] == "generated"]
    if measured != expected:
        raise ValueError("Vivado did not generate the complete pinned input SERDES matrix")
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    bitread = args.openxc7 / "bin/bitread"
    streams = {case: run / f"{case}.bit" for case, _, _ in expected}
    streams["reference"] = run / "reference.bit"
    baseline = decode_bits(bitread, part, streams["baseline"])
    if decode_bits(bitread, part, streams["reference"]) != baseline:
        raise ValueError("Applying the explicit baseline settings changed frame data")

    roles = {pin: {} for pin in SITES}
    for case in CASES:
        changed = baseline ^ decode_bits(bitread, part, streams[case])
        for pin, words in WORDS.items():
            roles[pin][case] = {coord for coord in changed if coord[1] in words}
        if any(not (0 <= int(frame, 16) - 0x00400000 < 42 and 22 <= word <= 25)
               for frame, word, _ in changed):
            raise ValueError(f"The input SERDES control {case} changed data outside the I/O window")
        if any(len(roles[pin][case]) != 1 for pin in SITES):
            raise ValueError(f"Expected one frame position per pin for {case}")

    for pin, cases in HELD_OUT.items():
        held_out = baseline.copy()
        for case in cases:
            held_out ^= roles[pin][case]
        if decode_bits(bitread, part, streams[f"held_{pin.lower()}"]) != held_out:
            raise ValueError(f"The {pin} held-out settings differ from the predicted complete frame data")
    varied = set().union(*(bits for cases in roles.values() for bits in cases.values()))
    if len(varied) != len(CASES) * len(SITES):
        raise ValueError("Two input SERDES controls share a frame position")
    with args.essential_unmapped.open() as source:
        pending = {(row["frame"], int(row["word"]), bit)
                   for row in csv.DictReader(source, delimiter="\t") for bit in range(32)
                   if int(row["essential_mask_without_role"], 16) & (1 << bit)}
    driver = Path(__file__).with_name("io_iserdes_sweep.tcl")
    record = {
        "part": PART, "vivado": "2026.2", "vivado_build": "6713330",
        "status": "controlled-io-verified",
        "scope": "DDR width-four networking ISERDESE2 input controls with fixed receiver sites and routes",
        "sites_by_pin": SITES, "settings": CASES,
        "positions": len(varied), "controlled_frame_masks": compact_masks(varied),
        "changes_by_pin": {pin: {case: {position(coord): int(coord not in baseline) for coord in sorted(bits)}
                                 for case, bits in cases.items()} for pin, cases in roles.items()},
        "held_out_components_by_pin": HELD_OUT,
        "held_out_result": "exact-decoded-frame-data-match",
        "formerly_unattributed_essential_positions": sorted(map(position, pending & varied)),
        "essential_unmapped_sha256": digest(args.essential_unmapped),
        "frame_decoder_part_yaml_sha256": digest(part), "driver_sha256": digest(driver),
        "source_sha256": digest(driver.with_name("io_iserdes_probe.v")),
        "constraints_sha256": digest(driver.with_name("io_iserdes_pins.xdc")),
        "settings_sha256": digest(settings), "checkpoint_sha256": digest(run / "reference.dcp"),
        "bitstreams_sha256": {case: digest(stream) for case, stream in streams.items()},
        "route_counts": route_counts(run / "route-status.rpt"),
    }
    (run / "io-iserdes-verification.json").write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")
    print(f"Verified {len(varied)} input SERDES positions, including {len(pending & varied)} essential positions")


if __name__ == "__main__":
    main()
