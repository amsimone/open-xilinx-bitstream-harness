#!/usr/bin/env python3
"""Verify the fixed-route MMCM spread-spectrum profiles in both Basys 3 regions."""

import argparse
import csv
import json
from pathlib import Path

from compare_fasm_replay import coordinate, position
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks


CONTROLS = {
    "low_bandwidth": "base", "center_high": "low_bandwidth", "center_low": "center_high",
    "down_high": "center_high", "down_low": "center_high", "spread_period": "center_high",
    "spread_and_fine": "center_high",
}


def profiles(run, read):
    with (run / "settings.tsv").open() as table:
        settings = list(csv.DictReader(table, delimiter="\t"))
    requested = "".join(f"{row['case']}\t{row['settings']}\n" for row in settings)
    if (requested != (run / "controls.tsv").read_text() or any(row["status"] != "generated" for row in settings)
            or {row["case"] for row in settings} != {"base", *CONTROLS}):
        raise ValueError(f"The spread-spectrum sweep differs from the requested legal controls in {run}")
    images = {row["case"]: run / f"{row['case']}.bit" for row in settings}
    values = {name: read(path) for name, path in images.items()}
    return {name: {"signed_delta": to_absolute(changes(values[parent], values[name])),
                   "comparison_case": parent, "reference_bitstream_sha256": digest(images[parent]),
                   "bitstream_sha256": digest(images[name])} for name, parent in CONTROLS.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("lower", "upper", "lower_checkpoint", "upper_checkpoint", "predictions"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    part = args.openxc7 / "share/prjxray-db/artix7" / PART / "part.yaml"

    def read(path):
        return read_stream(args.openxc7, part, path)

    lower, upper = (profiles(run, read) for run in (args.lower, args.upper))
    if (args.lower / "controls.tsv").read_bytes() != (args.upper / "controls.tsv").read_bytes():
        raise ValueError("The two MMCM regions must use the same effective spread-spectrum settings")
    plan = json.loads(args.predictions.read_text())
    all_positions = set()
    for name in CONTROLS:
        predicted = {}
        for key, value in lower[name]["signed_delta"].items():
            address, word, bit = coordinate(key)
            predicted[position((f"{int(address, 16) - 0x400000:08x}", word, bit))] = value
        if plan["part"] != PART or plan["signed_deltas"][name] != predicted or upper[name]["signed_delta"] != predicted:
            raise ValueError(f"The upper MMCM did not match its complete signed prediction for {name}")
        for region in (lower, upper):
            all_positions.update(coordinate(key) for key in region[name]["signed_delta"])
    data = {**TOOL, "status": "controlled-mmcm-spread-spectrum-transferred", "positions": len(all_positions),
            "scope": "Fixed 1 GHz VCO, LOW bandwidth, all four requested spread modes, one alternate 20 us modulation period and fine phase interaction",
            "controls_sha256": digest(args.lower / "controls.tsv"), "predictions_sha256": digest(args.predictions),
            "lower_checkpoint_sha256": digest(args.lower_checkpoint), "upper_checkpoint_sha256": digest(args.upper_checkpoint),
            "controlled_frame_masks": compact_masks(all_positions), "lower": lower, "upper": upper}
    print(json_text(data), end="")


if __name__ == "__main__":
    main()
