#!/usr/bin/env python3
"""Verify differential input termination and power at a fixed pin pair."""

import argparse
import csv
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import position, route_counts
from lut_bank import PART, digest
from verify_lut_bank import relative_coordinate, relative_text
from verify_lut_sweep import decode_bits
from verify_ram_reference import compact_masks
import xc7target


SETTINGS = {"baseline": (0, 1), "termination": (1, 1), "full_power": (0, 0), "held_out": (1, 0)}
CONTROLS = ("termination", "full_power")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--model", type=Path, help="Previously verified record for the same IOB tile type")
    parser.add_argument("--essential-unmapped", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    package = part.with_name("package_pins.csv")
    run = args.run
    settings = run / "settings.tsv"
    with settings.open() as source:
        rows = list(csv.DictReader(source, delimiter="\t"))
    actual = {row["case"]: (int(row["termination"]), int(row["low_power"])) for row in rows}
    pins = {(row["positive_pin"], row["negative_pin"], row["output_pin"]) for row in rows}
    if (len(rows) != len(SETTINGS) or actual != SETTINGS or len(pins) != 1
            or {row["standard"] for row in rows} != {"LVDS_25"}):
        raise ValueError("The pin pair or controlled test settings changed")
    (positive, negative, output), = pins
    with package.open() as source:
        pinout = {row["pin"]: row for row in csv.DictReader(source)}
    p, n, o = (pinout[pin] for pin in (positive, negative, output))
    tile = p["tile"]
    if (tile != n["tile"] or p["bank"] == o["bank"] or p["site"] == n["site"]
            or p["pin_function"].split("_")[1][-1] != "P"
            or n["pin_function"].split("_")[1][-1] != "N"):
        raise ValueError("Expected a P/N pair and an output in another bank")
    info = Database(str(root), PART).grid().gridinfo_at_tilename(tile)
    layout = info.bits[BlockType.CLB_IO_CLK]
    bitread = args.openxc7 / "bin/bitread"
    streams = {case: run / f"{case}.bit" for case in SETTINGS}
    baseline = decode_bits(bitread, part, streams["baseline"])
    changes = {}
    roles = {}
    expected = {}
    if args.model:
        model = json.loads(args.model.read_text())
        if (model["part"] != PART or model["tile_type"] != info.tile_type
                or model["status"] != "controlled-io-verified"):
            raise ValueError("Expected an accepted differential model for this IOB tile type")
        for case in CONTROLS:
            expected[case] = set()
            for encoded in model["relative_controls"][case]:
                minor, word, bit, value = relative_coordinate(encoded)
                coord = f"{layout.base_address + minor:08x}", layout.offset + word, bit
                if (coord in baseline) == bool(value):
                    raise ValueError(f"Baseline differs from the transferred model at {position(coord)}")
                expected[case].add(coord)
    for case in CONTROLS:
        measured = baseline ^ decode_bits(bitread, part, streams[case])
        if len(measured) != 2 or (args.model and measured != expected[case]):
            raise ValueError(f"The measured {case} control does not match its scope or transfer prediction")
        changes[case] = measured
        roles[case] = []
        for frame, word, bit in sorted(measured):
            minor, local_word = int(frame, 16) - layout.base_address, word - layout.offset
            if not 0 <= minor < layout.frames or not 0 <= local_word < layout.words:
                raise ValueError(f"The {case} control changed data outside {tile}")
            roles[case].append(relative_text((minor, local_word, bit, int((frame, word, bit) not in baseline))))
    varied = changes["termination"] | changes["full_power"]
    if len(varied) != 4 or decode_bits(bitread, part, streams["held_out"]) != baseline ^ varied:
        raise ValueError("The combined case does not match the four independent frame changes")

    pending = set()
    if args.essential_unmapped:
        with args.essential_unmapped.open() as source:
            pending = {(row["frame"], int(row["word"]), bit)
                       for row in csv.DictReader(source, delimiter="\t")
                       for bit in range(32) if int(row["essential_mask_without_role"], 16) & (1 << bit)}
    driver = Path(__file__).with_name("io_differential_sweep.tcl")
    result = {
        "part": PART, "vivado": "2026.2", "vivado_build": "6713330", "standard": "LVDS_25",
        "status": "controlled-io-verified", "scope": "Differential input termination and power at fixed package pins",
        "positive_pin": positive, "negative_pin": negative, "output_pin": output,
        "tile": tile, "tile_type": info.tile_type, "settings": SETTINGS,
        "positions": len(varied), "relative_controls": roles, "controlled_frame_masks": compact_masks(varied),
        "held_out_result": "exact-decoded-frame-data-match",
        "formerly_unattributed_essential_positions": sorted(map(position, pending & varied)),
        "settings_sha256": digest(settings), "checkpoint_sha256": digest(run / "differential.dcp"),
        "frame_decoder_part_yaml_sha256": digest(part), "package_pins_sha256": digest(package),
        "driver_sha256": digest(driver), "source_sha256": digest(driver.with_name("io_differential_probe.v")),
        "bitstreams_sha256": {case: digest(stream) for case, stream in streams.items()},
        "route_counts": route_counts(run / "route-status.rpt"),
    }
    if args.model:
        result["model_sha256"] = digest(args.model)
    if args.essential_unmapped:
        result["essential_unmapped_sha256"] = digest(args.essential_unmapped)
    (run / "io-differential-verification.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(f"Verified four differential controls at {positive}/{negative}, including {len(pending & varied)} priority positions")


if __name__ == "__main__":
    main()
