#!/usr/bin/env python3
"""Assemble measured PCI modes into the unchanged OpenXC7 frame payload."""

import argparse
import csv
import json
from pathlib import Path
import subprocess
import sys

from prjxray.db import Database

from compare_fasm_replay import position
from lut_bank import PART, digest
from verify_io_pci import FIXTURES, coordinate, layouts, plan_cases
from verify_lut_sweep import decode_bits
import xc7target


def apply_controls(ledger, destination, selected, fields, *,
                   feature_suffix="IOSTANDARD.PCI33_3", tile_type="IOB"):
    patch = {position(coord) for name in selected for coord in fields[name]}
    with ledger.open() as source, destination.open("w", newline="") as output:
        rows = csv.DictReader(source, delimiter="\t")
        writer = csv.DictWriter(output, fieldnames=rows.fieldnames, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            if row["frame_bits"]:
                assignments = [item for item in row["frame_bits"].split(";") if item.split("=")[0] not in patch]
                if not assignments:
                    continue
                row["frame_bits"] = ";".join(assignments)
            writer.writerow(row)
        for name in sorted(selected):
            writer.writerow({
                "feature": f"{name}.{feature_suffix}", "index": 0, "origin": "vivado-controlled",
                "tile_type": tile_type, "xray_status": "bit_mapping",
                "frame_bits": ";".join(f"{position(coord)}={value}" for coord, value in sorted(fields[name].items())),
            })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("replay", type=Path)
    parser.add_argument("sweep", type=Path)
    parser.add_argument("codec", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    model_path = args.sweep / "io-pci-verification.json"
    model = json.loads(model_path.read_text())
    open_stream = args.build / "design.bit"
    ledger = args.build / "feature-ledger.tsv"
    replay = json.loads((args.replay / "replay-verification.json").read_text())
    if (model["status"] != "controlled-io-pci-transferred" or model["part"] != PART
            or model["checkpoint_sha256"] != digest(args.replay / "replay.dcp")
            or model["frame_decoder_part_yaml_sha256"] != digest(part)
            or replay["open_bitstream_sha256"] != digest(open_stream)
            or replay["build_feature_ledger_sha256"] != digest(ledger)):
        raise ValueError("The PCI sweep, replay, and OpenXC7 build do not match")
    ports = FIXTURES[model["fixture"]]
    windows = layouts(part.with_name("package_pins.csv"), Database(str(root), PART), ports)
    fields = {name: dict(coordinate(layout, field) for field in model["templates"][kind])
              for name, (kind, layout) in windows.items()}
    cases = plan_cases(ports, model["fixture"])
    streams = {case: args.sweep / f"{case}.bit" for case in ("baseline", *model["held_out_results"])}
    for case, stream in streams.items():
        if digest(stream) != model["bitstreams_sha256"][case]:
            raise ValueError(f"The saved Vivado PCI image changed in {case}")

    args.output.mkdir()
    layout = args.output / "layout.txt"
    export = Path(__file__).resolve().parent.parent / "openxc7/export-part-layout.py"
    subprocess.run([sys.executable, export, part, layout], check=True)
    codec = args.codec.resolve()
    reference = args.output / "open.bin"
    unmodified = args.output / "unchanged.bin"
    subprocess.run([codec, "payload", open_stream, reference], check=True)
    subprocess.run([codec, "assemble-basys3", layout, ledger, unmodified], check=True)
    if unmodified.read_bytes() != reference.read_bytes():
        raise ValueError("The encoder does not reproduce the unmodified OpenXC7 payload")

    bitread = args.openxc7 / "bin/bitread"
    baseline = decode_bits(bitread, part, open_stream)
    vivado_base = decode_bits(bitread, part, streams["baseline"])
    results = {}
    for case in model["held_out_results"]:
        selected = cases[case]
        changed = set().union(*(set(fields[name]) for name in selected))
        for name in selected:
            if any((coord in baseline) == bool(value) for coord, value in fields[name].items()):
                raise ValueError(f"OpenXC7 baseline disagrees with the measured PCI polarity at {name}")
        case_ledger = args.output / f"{case}.tsv"
        payload = args.output / f"{case}.bin"
        apply_controls(ledger, case_ledger, selected, fields)
        subprocess.run([codec, "assemble-basys3", layout, case_ledger, payload], check=True)
        actual = baseline ^ decode_bits(bitread, part, payload)
        expected = vivado_base ^ decode_bits(bitread, part, streams[case])
        if actual != expected or actual != changed:
            raise ValueError(f"{case} differs at {len(actual ^ expected)} frame positions")
        results[case] = {"ports": sorted(selected), "positions": len(actual),
                         "bitstream_sha256": digest(payload), "vivado_sha256": digest(streams[case]),
                         "resolved_ledger_sha256": digest(case_ledger)}
        print(f"{case} matched Vivado at all {len(actual)} changed frame positions")
    record = {
        "part": PART, "scope": "PCI33_3 frame changes in a fixed-route Basys 3 OpenXC7 build",
        "result": "all-held-out-frame-deltas-match-vivado",
        "unmodified_payload_byte_exact": True,
        "build_sha256": digest(open_stream), "replay_verification_sha256": digest(args.replay / "replay-verification.json"),
        "codec_sha256": digest(codec), "part_layout_sha256": digest(layout),
        "pci_verification_sha256": digest(model_path), "original_resolved_ledger_sha256": digest(ledger),
        "held_out": results,
    }
    (args.output / "pci-assembly-verification.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
