#!/usr/bin/env python3
"""Check CRC generation against independent Vivado CRC-off/on reference pairs."""

import argparse
from collections import defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from verify_lut_sweep import decode_bits
import xc7target


PART = xc7target.PART


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def write_frame_ledger(bitread, part, source, ledger):
    by_frame = defaultdict(list)
    for frame, word, bit in sorted(decode_bits(bitread, part, source)):
        by_frame[frame].append(f"{frame}_{word:03d}_{bit:02d}=1")
    with ledger.open("x", newline="") as output:
        writer = csv.writer(output, delimiter="\t", lineterminator="\n")
        writer.writerow(("feature", "index", "origin", "tile_type", "xray_status", "frame_bits"))
        for frame, positions in by_frame.items():
            writer.writerow((f"FRAME.{frame}", 0, "vivado-crc-off-reference",
                             "FRAME", "bit_mapping", ";".join(positions)))


def compare(codec, layout, bitread, part, disabled, enabled, run):
    ledger = run / "measured-frame-data.tsv"
    write_frame_ledger(bitread, part, disabled, ledger)

    evidence = {}
    for profile, source, flags in (("crc-off", disabled, []), ("crc-on", enabled, ["--crc"])):
        expected = run / f"{profile}-reference.bin"
        observed = run / f"{profile}-generated.bin"
        subprocess.run([codec, "payload", source, expected], check=True)
        subprocess.run([codec, "assemble-basys3", *flags, layout, ledger, observed], check=True)
        if observed.read_bytes() != expected.read_bytes():
            raise ValueError(f"Byte mismatch for {profile} reference {source}")
        evidence[profile] = {
            "bitstream_sha256": digest(source),
            "byte_exact_raw_payload_sha256": digest(observed),
        }
    crc = subprocess.check_output([codec, "verify-crc", run / "crc-on-generated.bin"],
                                  text=True).strip()
    if crc != "Verified 2 configuration CRC checks":
        raise ValueError(f"Unexpected CRC verification result: {crc}")
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("codec", type=Path)
    parser.add_argument("--pair", nargs=2, type=Path, action="append", required=True,
                        metavar=("CRC_OFF", "CRC_ON"))
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    args.run.mkdir()
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    bitread = args.openxc7 / "bin/bitread"
    project = Path(__file__).resolve().parents[1]
    layout = args.run / "part-layout.txt"
    subprocess.run([args.openxc7 / "venv/bin/python", project / "openxc7/export-part-layout.py",
                    part, layout], check=True)
    codec = args.codec.resolve(strict=True)
    result = []
    for index, (off, on) in enumerate(args.pair, 1):
        output = args.run / f"pair-{index}"
        output.mkdir()
        result.append(compare(codec, layout, bitread, part, off, on, output))
        print(f"Matched both Vivado payloads in pair {index}")
    report = {
        "part": PART, "vivado": "2026.2", "vivado_build": "6713330",
        "scope": "Full uncompressed raw programming profile, two configuration CRC words per pair",
        "frame_data_source": "Each CRC-off Vivado reference, decoded as physical frame assignments",
        "reference_pairs": result,
        "part_layout_sha256": digest(layout),
        "frame_decoder_part_yaml_sha256": digest(part),
    }
    (args.run / "configuration-crc-validation.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
