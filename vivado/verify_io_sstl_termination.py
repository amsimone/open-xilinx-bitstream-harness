#!/usr/bin/env python3
"""Check the fixed-route SSTL15 input termination sweep and combined setting."""

import argparse
import csv
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import position, route_counts
from lut_bank import PART, digest
from verify_lut_sweep import decode_bits
from verify_ram_reference import compact_masks
import xc7target


SETTINGS = {
    "baseline": ("NONE", "NONE"),
    "left40": ("UNTUNED_SPLIT_40", "NONE"),
    "left50": ("UNTUNED_SPLIT_50", "NONE"),
    "left60": ("UNTUNED_SPLIT_60", "NONE"),
    "right60": ("NONE", "UNTUNED_SPLIT_60"),
    "held_out": ("UNTUNED_SPLIT_40", "UNTUNED_SPLIT_60"),
}


def stepdown_positions(database, changes, baseline):
    matched = set()
    frames = {int(frame, 16) for frame, _, _ in changes}
    grid = database.grid()
    for tile in grid.tiles():
        info = grid.gridinfo_at_tilename(tile)
        geometry = info.bits.get(BlockType.CLB_IO_CLK)
        if geometry is None or not any(geometry.base_address <= frame < geometry.base_address + geometry.frames
                                       for frame in frames):
            continue
        alias = geometry.alias
        tile_type = alias.tile_type if alias else info.tile_type
        offset = alias.start_offset if alias else 0
        template = database.get_tile_segbits(tile_type).segbits.get(BlockType.CLB_IO_CLK, {})
        for name, bits in template.items():
            if not name.endswith(".STEPDOWN"):
                continue
            local = [(bit.word_column, bit.word_bit // 32 - offset, bit.word_bit % 32, bit.isset) for bit in bits]
            if not all(0 <= minor < geometry.frames and 0 <= word < geometry.words for minor, word, _, _ in local):
                continue
            for minor, word, bit, value in local:
                coord = (f"{geometry.base_address + minor:08x}", geometry.offset + word, bit)
                if coord in changes and (coord not in baseline) == value:
                    matched.add(coord)
    return matched


def input_field(database, name):
    tile = "LIOB33_X0Y43"
    grid = database.grid()
    info = grid.gridinfo_at_tilename(tile)
    return {(f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32): bit.isset
            for _, bit in grid.get_tile_segbits_at_tilename(tile).feature_to_bits(info.bits, name)}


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
        rows = list(csv.DictReader(source, delimiter="\t"))
    if ([(row["case"], (row["V16"], row["V17"])) for row in rows] != list(SETTINGS.items())
            or any(float(row["bank14_vref"]) != 0.75 for row in rows)):
        raise ValueError("Vivado did not emit the expected SSTL15 settings")

    bitread = args.openxc7 / "bin/bitread"
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    streams = {case: run / f"{case}.bit" for case in SETTINGS}
    images = {case: decode_bits(bitread, part, streams[case]) for case in SETTINGS if case != "held_out"}
    baseline = images["baseline"]
    changes = {case: baseline ^ bits for case, bits in images.items() if case != "baseline"}
    shared = set.intersection(*changes.values())
    local = {case: bits - shared for case, bits in changes.items()}
    left = set().union(*(bits for case, bits in local.items() if case.startswith("left")))
    right = local["right60"]
    if not all(local.values()) or not left.isdisjoint(right):
        raise ValueError("The two input pins share positions outside the common bank response")
    prediction = baseline ^ shared ^ local["left40"] ^ right
    if decode_bits(bitread, part, streams["held_out"]) != prediction:
        raise ValueError("The predicted combined termination settings differ from Vivado")

    database = Database(str(part.parent.parent), PART)
    stepdown = stepdown_positions(database, shared, baseline)
    before_name = "LIOB33.IOB_Y0.LVCMOS25_LVCMOS33_LVTTL.IN"
    after_name = "LIOB33.IOB_Y0.LVCMOS12_LVCMOS15_LVCMOS18.IN"
    before = input_field(database, before_name)
    after = input_field(database, after_name)
    if before.keys() != after.keys():
        raise ValueError("The two E18 encodings use different positions")
    e18 = {coord for coord, value in before.items() if after[coord] != value}
    if (shared != stepdown | e18
            or any((coord in baseline) != value for coord, value in before.items())
            or any((coord in bits) != value for case, bits in images.items() if case != "baseline"
                   for coord, value in after.items())):
        raise ValueError("The shared changes differ from STEPDOWN and the E18 input encoding")
    varied = left | right | shared
    with args.essential_unmapped.open() as source:
        pending = {(row["frame"], int(row["word"]), bit)
                   for row in csv.DictReader(source, delimiter="\t")
                   for bit in range(32) if int(row["essential_mask_without_role"], 16) & (1 << bit)}
    driver = Path(__file__).with_name("io_sstl_termination.tcl")
    record = {
        "part": PART, "vivado": "2026.2", "vivado_build": "6713330",
        "status": "controlled-io-verified",
        "scope": "Single-ended SSTL15 split termination at the fixed V16 and V17 inputs",
        "pins": ["V16", "V17"], "bank": 14, "internal_vref": 0.75, "settings": SETTINGS,
        "positions": len(varied), "controlled_frame_masks": compact_masks(varied),
        "per_pin_positions": sorted(map(position, left | right)),
        "stepdown_positions": sorted(map(position, stepdown)),
        "e18_config_pin_input_encoding": {
            "baseline": before_name, "termination_enabled": after_name,
            "changed_positions": sorted(map(position, e18)),
        },
        "changes_by_setting": {case: {position(coord): int(coord not in baseline) for coord in sorted(bits)}
                               for case, bits in changes.items()},
        "held_out_result": "exact-decoded-frame-data-match",
        "formerly_unattributed_essential_positions": sorted(map(position, pending & varied)),
        "essential_unmapped_sha256": digest(args.essential_unmapped),
        "settings_sha256": digest(settings), "checkpoint_sha256": digest(run / "sstl.dcp"),
        "frame_decoder_part_yaml_sha256": digest(part), "driver_sha256": digest(driver),
        "source_sha256": digest(driver.with_name("io_sstl_probe.v")),
        "bitstreams_sha256": {case: digest(stream) for case, stream in streams.items()},
        "route_counts": route_counts(run / "route-status.rpt"),
    }
    (run / "io-sstl-termination-verification.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    print(f"Verified {len(left | right)} per-pin and {len(shared)} shared positions, including "
          f"{len(pending & varied)} priority positions")


if __name__ == "__main__":
    main()
