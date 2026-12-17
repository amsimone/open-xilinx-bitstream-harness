#!/usr/bin/env python3
"""Compare pending essential flags on two designs using the same package pins."""

import argparse
from collections import Counter
import csv
import gzip
from pathlib import Path
from zipfile import ZipFile

from audit_essential_bits import essential_file, frame_offsets, tile_windows
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text
from verify_ram_bank_transfer import read_frames
import xc7target


def package_constraints(lines):
    return sorted(" ".join(line.split()) for line in lines if line.lstrip().startswith("set_property") and "PACKAGE_PIN" in line)


def load_flags(directory, checkpoint, bitread, part, expected_pins):
    bitstream = directory / "essential.bit"
    ebc = bitstream.with_suffix(".ebc")
    ebd = bitstream.with_suffix(".ebd")
    content_header, content = essential_file(ebc)
    mask_header, flags = essential_file(ebd)
    design_name = content_header["Design name"].split(";SW_CRC=", 1)[0]
    if (mask_header["Type"] != "essential" or mask_header["Design name"].split(";SW_CRC=", 1)[0] != design_name
            or len(content) != len(flags)):
        raise ValueError(f"The essential mask does not belong to the frame contents in {directory}")
    with ZipFile(checkpoint) as archive:
        top = design_name.split(";", 1)[0]
        observed_pins = package_constraints(archive.read(f"{top}.xdc").decode().splitlines())
    if observed_pins != expected_pins:
        raise ValueError(f"The package constraints in {checkpoint} differ from the shared XDC")
    checkpoint_frames = read_frames(bitread, part, checkpoint.with_suffix(".bit"))
    if checkpoint_frames != read_frames(bitread, part, bitstream):
        raise ValueError(f"The essential frame contents differ from the checkpoint reference in {directory}")
    offsets = frame_offsets(checkpoint_frames, content)
    proof = {"bitstream_sha256": digest(bitstream), "ebc_sha256": digest(ebc), "ebd_sha256": digest(ebd),
             "checkpoint_sha256": digest(checkpoint), "reference_sha256": digest(checkpoint.with_suffix(".bit"))}
    return flags, offsets, checkpoint_frames, proof


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("direct", type=Path)
    parser.add_argument("idelay", type=Path)
    parser.add_argument("direct_checkpoint", type=Path)
    parser.add_argument("idelay_checkpoint", type=Path)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("package_xdc", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    database = xc7target.database(args.openxc7)
    part = database / PART / "part.yaml"
    bitread = args.openxc7 / "bin/bitread"
    expected_pins = package_constraints(args.package_xdc.read_text().splitlines())
    if len(expected_pins) != 10:
        raise ValueError("Expected eight package inputs, a clock, and an LED")
    direct, direct_offsets, direct_frames, direct_proof = load_flags(
        args.direct, args.direct_checkpoint, bitread, part, expected_pins)
    idelay, idelay_offsets, idelay_frames, idelay_proof = load_flags(
        args.idelay, args.idelay_checkpoint, bitread, part, expected_pins)
    if direct_offsets != idelay_offsets:
        raise ValueError("The two routed designs use different essential mask frame layouts")
    pending = {}
    with gzip.open(args.ledger, "rt") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            bits = int(row["essential_without_role"], 16)
            if bits:
                pending[int(row["frame"], 16), int(row["word"])] = bits
    windows = tile_windows(database, pending)
    categories = ("direct_only", "idelay_only", "both", "neither")
    counts = Counter(dict.fromkeys(categories, 0))
    changed = counts.copy()
    for (frame, word), bits in pending.items():
        if not any(kind in {"LIOB33", "RIOB33"} for _, kind in windows.get((frame, word), [])):
            continue
        offset = direct_offsets[frame] + word
        d, i = direct[offset] & bits, idelay[offset] & bits
        delta = direct_frames[frame][word] ^ idelay_frames[frame][word]
        for category, mask in zip(categories, (d & ~i, i & ~d, d & i, bits & ~(d | i)), strict=True):
            counts[category] += mask.bit_count()
            changed[category] += (mask & delta).bit_count()
    report = {**TOOL, **counts, "pending_positions": counts.total(), "changed_frame_values": changed,
              "status": "same-package-pin-essential-masks-compared",
              "scope": "Pending essential flags in I/O windows with shared package pin constraints",
              "ledger_sha256": digest(args.ledger), "package_xdc_sha256": digest(args.package_xdc), "package_constraints": expected_pins,
              "profiles": {"direct": direct_proof, "idelay": idelay_proof}, "driver_sha256": digest(Path(__file__))}
    print(json_text(report), end="")


if __name__ == "__main__":
    main()
