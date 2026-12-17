#!/usr/bin/env python3
"""Check high-range bank fields for receiver-only differential usage."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vivado"))
from prjxray.db import Database

from differential_output_corrections import bank_io_tile
from verify_io_differential_input import PART, mapped, serialize
from verify_lut_sweep import decode_bits
from verify_ram_reference import digest
import xc7target


COMMON = "ONLY_DIFF_IN_USE"
STANDARDS = ("LVDS_25", "TMDS_33")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("standard", choices=STANDARDS)
    parser.add_argument("baseline", type=Path, help="open bitstream before restricting bank fields to transmitters")
    parser.add_argument("corrected", type=Path)
    parser.add_argument("--tile", action="append", required=True, help="paired receiver tile")
    parser.add_argument("--native", type=Path, action="append", required=True, help="native receiver-only comparison")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    grid = Database(str(root), PART).grid()
    names = {COMMON, *(f"{standard}_IN_USE" for standard in STANDARDS)}
    fields = {}
    for line in (root / "segbits_hclk_ioi3.db").read_text().splitlines():
        key, *bits = line.split()
        if key.startswith("HCLK_IOI3.") and key.split(".")[1] in names:
            fields[key.split(".")[1]] = bits
    if fields.keys() != names or any(field.startswith("!") for bits in fields.values() for field in bits):
        raise ValueError("Unexpected high-range bank fields in the pinned database")
    owners = sorted({bank_io_tile(grid, tile) for tile in args.tile})
    all_fields = set()
    changed_fields = {}
    for owner in owners:
        for name, bits in fields.items():
            positions = mapped(grid, owner, dict.fromkeys(bits, 0))
            all_fields.update(positions)
            if name in (COMMON, f"{args.standard}_IN_USE"):
                changed_fields.update(positions)
    bitread = args.openxc7 / "bin/bitread"
    before = decode_bits(bitread, part, args.baseline)
    after = decode_bits(bitread, part, args.corrected)
    delta = {coord: int(coord in after) for coord in before ^ after}
    if delta != changed_fields or all_fields & after:
        raise ValueError("The corrected open bank fields or full signed delta differ from prediction")
    for path in args.native:
        if all_fields & decode_bits(bitread, part, path):
            raise ValueError(f"Native receiver-only bank fields are set in {path}")
    record = {"part": PART, "owners": owners, "standard": args.standard, "receiver_tiles": args.tile,
              "native_bitstream_sha256": [digest(path) for path in args.native],
              "open_baseline_sha256": digest(args.baseline), "open_corrected_sha256": digest(args.corrected),
              "absolute_bank_fields_checked": len(all_fields), "complete_signed_delta": serialize(delta),
              "status": "exact-decoded-frame-delta-match"}
    print(json.dumps(record, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
