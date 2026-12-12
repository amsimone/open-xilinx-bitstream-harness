#!/usr/bin/env python3
"""Classify the reference build's feature entries using controlled evidence."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path


def read_json(path):
    data = path.read_bytes()
    return json.loads(data), sha256(data).hexdigest()


def add_lut_positions(checked, mapping, crosscheck):
    init = int(crosscheck["init"], 16)
    for entry in mapping["entries"]:
        enabled = ((init >> entry["init_bit"]) & 1) == entry["set_when_init_bit_is"]
        for row in entry["words"]:
            mask = int(row["mask"], 16)
            for bit in range(32):
                if mask & (1 << bit):
                    coord = f"{int(row['frame'], 16):08x}_{row['word']:03d}_{bit:02d}"
                    checked[coord] = int(enabled), "controlled_lut_sweep"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("lut_mapping", type=Path)
    parser.add_argument("ff_mux_record", type=Path)
    parser.add_argument("--ff-modes", type=Path)
    args = parser.parse_args()

    ledger, _ = read_json(args.run / "build-ledger.json")
    bitstream_hash = sha256((args.run / "design.bit").read_bytes()).hexdigest()
    lut, lut_hash = read_json(args.lut_mapping)
    crosscheck = ledger["lut_crosscheck"]
    if crosscheck["mapping_sha256"] != lut_hash or crosscheck["open_bitstream_sha256"] != bitstream_hash:
        raise SystemExit("LUT crosscheck and mapping must refer to this build")
    checked = {}
    add_lut_positions(checked, lut, crosscheck)

    mux, mux_hash = read_json(args.ff_mux_record)
    mux_result = mux["results"]["open"]
    if not mux_result["matched"] or mux_result["bitstream_sha256"] != bitstream_hash:
        raise SystemExit("FF mux record must refer to this build")
    for coordinate, value in mux_result["observed"].items():
        if coordinate in checked and checked[coordinate][0] != value:
            raise SystemExit(f"Contradictory evidence at {coordinate}")
        checked[coordinate] = value, "controlled_ff_mux_sweep"

    if args.ff_modes:
        modes, modes_hash = read_json(args.ff_modes)
        modes_result = modes["results"]["open"]
        if not modes_result["matched"] or modes_result["bitstream_sha256"] != bitstream_hash:
            raise SystemExit("FF mode record must refer to this build")
        for mode, coordinate in modes["prediction"]["coordinates"].items():
            value = modes_result["observed"][mode]
            if coordinate in checked and checked[coordinate][0] != value:
                raise SystemExit(f"Contradictory evidence at {coordinate}")
            checked[coordinate] = value, "controlled_ff_mode_sweep"

    totals = dict.fromkeys(("verified", "partially_verified", "upstream_only",
                           "no_direct_bits", "missing_mapping", "mismatch"), 0)
    positions = {}
    with (args.run / "feature-ledger.tsv").open() as source, (
        args.run / "feature-evidence.tsv"
    ).open("w", newline="") as output:
        reader = csv.DictReader(source, delimiter="\t")
        writer = csv.DictWriter(output, fieldnames=[
            *reader.fieldnames, "verification", "checked_positions", "evidence"
        ], delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for row in reader:
            assignments = {
                coordinate: int(value)
                for coordinate, value in (
                    field.split("=") for field in row["frame_bits"].split(";") if field
                )
            }
            for coordinate, value in assignments.items():
                positions[coordinate] = value
            present = [(value, checked[coordinate]) for coordinate, value in assignments.items()
                       if coordinate in checked]
            if not assignments:
                result = row["xray_status"]
            elif any(expected != observed for expected, (observed, _) in present):
                result = "mismatch"
            elif len(present) == len(assignments):
                result = "verified"
            elif present:
                result = "partially_verified"
            else:
                result = "upstream_only"
            totals[result] += 1
            writer.writerow({
                **row, "verification": result, "checked_positions": len(present),
                "evidence": ",".join(sorted({kind for _, (_, kind) in present})),
            })

    in_scope = checked.keys() & positions.keys()
    bit_totals = {
        "assigned_positions": len(positions),
        "controlled_positions": len(in_scope),
        "verified_set_frame_positions": sum(checked[position][0] and positions[position] == 1
                                            for position in in_scope),
        "observed_set_frame_positions": ledger["frame_audit"]["observed_set_bits"],
    }
    output = {"feature_evidence": totals, "position_evidence": bit_totals,
              "lut_mapping_sha256": lut_hash, "ff_mux_record_sha256": mux_hash}
    if args.ff_modes:
        output["ff_mode_record_sha256"] = modes_hash
    (args.run / "controlled-evidence.json").write_text(json.dumps(output, indent=2) + "\n")
    if totals["mismatch"]:
        raise SystemExit("Some ledger entries disagree with the controlled evidence")
    print(totals, bit_totals)


if __name__ == "__main__":
    main()
