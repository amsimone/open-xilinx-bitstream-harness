#!/usr/bin/env python3
"""Check the measured PHASER presence fields on fixed open clock probe layouts."""

import argparse
import json
from pathlib import Path
import subprocess

from compare_fasm_replay import coordinate
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
import xc7target


def verify(directory, output, region, input_profile, reference_profile, read, codec):
    image = directory / "design.bit"
    ledger = directory / "feature-ledger.tsv"
    layout, = directory.glob("encoder.*/layout.txt")
    lines = ledger.read_text().splitlines()
    base = read(image)
    roles = {"input": set(input_profile["unassigned_presence_positions"]),
             "reference": set(reference_profile["fixed_profile_presence_clears"])}
    if (len(roles["input"]) != 12 or len(roles["reference"]) != 68 or roles["input"] & roles["reference"]
            or any(coordinate(pos) in base for values in roles.values() for pos in values)
            or any(coordinate(pos) not in base for pos in input_profile["removed_routing_assignments"])):
        raise ValueError(f"Unexpected static routes or presence fields for the {region} clock probe")
    output.mkdir()
    results = {}
    for case, enables in (("input", ("input",)), ("reference", ("reference",)), ("both", ("input", "reference"))):
        combined = output / f"{case}-presence-assignments.tsv"
        additions = []
        for name in enables:
            selected = ";".join(f"{position}=1" for position in sorted(roles[name]))
            additions.append(f"PHASER.{name}.FIXED_PRESENCE_PROFILE\t0\tcontrolled-presence\tCMT\tbit_mapping\t{selected}")
        combined.write_text("\n".join([*lines, *additions]) + "\n")
        payload = output / f"{case}-presence.bin"
        subprocess.run([codec, "assemble-basys3", layout, combined, payload], check=True, stdout=subprocess.DEVNULL)
        actual = to_absolute(changes(base, read(payload)))
        expected = {position: 1 for name in enables for position in roles[name]}
        if actual != expected:
            raise ValueError(f"Unexpected complete frame delta for {region} PHASER {case} profile")
        results[case] = {"complete_signed_delta": actual, "payload_sha256": digest(payload),
                         "feature_ledger_sha256": digest(combined)}
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("lower", "upper", "definitions", "codec", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    part = xc7target.database(args.openxc7) / PART / "part.yaml"

    def read(image):
        return read_stream(args.openxc7, part, image)

    input_path = args.definitions / "basys3-phaser-input-presence-profile.json"
    reference_path = args.definitions / "basys3-phaser-ref-presence.json"
    input_config = json.loads(input_path.read_text())
    reference_config = json.loads(reference_path.read_text())
    if (input_config["part"] != PART or input_config["source_index"] != 0 or reference_config["part"] != PART):
        raise ValueError("Expected the two Basys 3 source-zero PHASER presence profiles")
    args.output.mkdir()
    results = {region: verify(directory, args.output / region, region, input_config["regions"][region],
                              reference_config["sites"][index], read, args.codec)
               for index, (region, directory) in enumerate((("lower", args.lower), ("upper", args.upper)))}
    record = {**TOOL, "status": "experimental-phaser-presence-profile-assembly-verified",
              "scope": "Fixed PHASER source-zero open clock probe with the measured input and reference presence profiles",
              "hardware": "pending", "input_definitions_sha256": digest(input_path),
              "reference_definitions_sha256": digest(reference_path), "regions": results}
    print(json_text(record), end="")


if __name__ == "__main__":
    main()
