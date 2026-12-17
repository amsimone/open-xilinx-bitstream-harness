#!/usr/bin/env python3
"""Verify output SERDES initialization, reset and tristate settings at E19."""

import argparse
import csv
import json
from pathlib import Path

from compare_fasm_replay import position, route_counts
from lut_bank import PART, digest
from verify_lut_sweep import decode_bits
from verify_ram_reference import compact_masks
import xc7target


SETTINGS = {
    "baseline": ("DDR", 4, 0, 0, 0, 0),
    "init_oq": ("DDR", 4, 1, 0, 0, 0),
    "init_tq": ("DDR", 4, 0, 1, 0, 0),
    "srval_oq": ("DDR", 4, 0, 0, 1, 0),
    "srval_tq": ("DDR", 4, 0, 0, 0, 1),
    "sdr": ("SDR", 1, 0, 0, 0, 0),
    "held_out": ("SDR", 1, 1, 0, 0, 1),
    "buffer": ("BUF", 1, 0, 0, 0, 0),
}
COMPONENTS = ("init_oq", "srval_tq", "sdr")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--essential-unmapped", type=Path, required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    run = args.run
    if "SW Build 6713330" not in (run / "console.log").read_text():
        raise ValueError("Expected the pinned Vivado build")
    settings = run / "settings.tsv"
    with settings.open() as source:
        rows = [(row["case"], (row["data_rate_tq"], *(int(row[name]) for name in
                 ("tristate_width", "init_oq", "init_tq", "srval_oq", "srval_tq"))))
                for row in csv.DictReader(source, delimiter="\t")]
    if rows != list(SETTINGS.items()):
        raise ValueError("Vivado did not apply the complete output SERDES matrix")

    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    bitread = args.openxc7 / "bin/bitread"
    streams = {case: run / f"{case}.bit" for case in SETTINGS}
    baseline = decode_bits(bitread, part, streams["baseline"])
    changes = {case: baseline ^ decode_bits(bitread, part, streams[case])
               for case in SETTINGS if case not in ("baseline", "held_out")}
    if not all(changes.values()):
        raise ValueError("An OSERDES mutation did not change any frame data")
    prediction = baseline.copy()
    for case in COMPONENTS:
        prediction ^= changes[case]
    if decode_bits(bitread, part, streams["held_out"]) != prediction:
        raise ValueError("The combined OSERDES case differs from the predicted frame image")
    pending = set()
    with args.essential_unmapped.open() as source:
        for row in csv.DictReader(source, delimiter="\t"):
            pending.update((row["frame"], int(row["word"]), bit) for bit in range(32)
                           if int(row["essential_mask_without_role"], 16) & (1 << bit))
    varied = set().union(*changes.values())
    if any(not (frame in {"0040001f", "00400020", "00400021"} and 87 <= word <= 90)
           for frame, word, _ in varied):
        raise ValueError("An OSERDES mutation changed frame data outside the E19 I/O window")
    driver = Path(__file__).with_name("io_oserdes_sweep.tcl")
    record = {
        "part": PART, "vivado": "2026.2", "vivado_build": "6713330",
        "status": "controlled-io-verified",
        "scope": "DDR width-four OSERDES data with fixed placement and routes and varied tristate controls",
        "site": "OLOGIC_X0Y43", "output_pin": "E19", "settings": SETTINGS,
        "positions": len(varied), "controlled_frame_masks": compact_masks(varied),
        "changes_by_setting": {case: {position(coord): int(coord not in baseline) for coord in sorted(bits)}
                               for case, bits in changes.items()},
        "held_out_components": COMPONENTS, "held_out_result": "exact-decoded-frame-data-match",
        "formerly_unattributed_essential_positions": sorted(map(position, pending & varied)),
        "essential_unmapped_sha256": digest(args.essential_unmapped),
        "frame_decoder_part_yaml_sha256": digest(part), "driver_sha256": digest(driver),
        "source_sha256": digest(driver.with_name("io_oserdes_probe.v")),
        "constraints_sha256": digest(driver.with_name("io_oserdes_pins.xdc")),
        "settings_sha256": digest(settings), "checkpoint_sha256": digest(run / "io.dcp"),
        "bitstreams_sha256": {case: digest(stream) for case, stream in streams.items()},
        "route_counts": route_counts(run / "route-status.rpt"),
    }
    (run / "io-oserdes-verification.json").write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")
    print(f"Verified {len(varied)} OSERDES positions, including {len(pending & varied)} priority positions")


if __name__ == "__main__":
    main()
