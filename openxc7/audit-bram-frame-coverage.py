#!/usr/bin/env python3
"""Locate block-RAM frame positions outside the verified INIT and INITP mapping."""

import argparse
from collections import Counter
import csv
import gzip
from hashlib import file_digest
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from part_layout import BLOCK_TYPES, FRAME_WORDS, data_mask, read_part_layout
from prjxray_corrections import PART, digest
import xc7target


def init_windows(database, transfers):
    records = [json.loads(path.read_text()) for path in transfers]
    if any(record["part"] != PART or record["status"] != "ram-init-transfer-verified" for record in records):
        raise ValueError("Expected the two verified Basys 3 RAM initialization transfers")
    masks = {int(word): int(mask, 16) for word, mask in records[0]["relative_word_masks"].items()}
    if any(record["relative_word_masks"] != records[0]["relative_word_masks"] for record in records):
        raise ValueError("The two transfers disagree on the relative BRAM data layout")
    grid = database.grid()
    windows = {tile: info.bits[BlockType.BLOCK_RAM] for tile in grid.tiles()
               if BlockType.BLOCK_RAM in (info := grid.gridinfo_at_tilename(tile)).bits}
    declared = {item["tile"]: (int(item["first"], 16), item["frames"], item["word_offset"])
                for record in records for item in record["tile_windows"]}
    if declared != {tile: (window.base_address, window.frames, window.offset) for tile, window in windows.items()}:
        raise ValueError("The verified transfers do not cover every BRAM window")
    model = {}
    for window in windows.values():
        if set(masks) != set(range(window.words)):
            raise ValueError("A BRAM window has a different word layout")
        for offset in range(window.frames):
            for word, mask in masks.items():
                key = window.base_address + offset, window.offset + word
                if key in model or mask & ~data_mask(key[1]):
                    raise ValueError("Overlapping or invalid BRAM windows")
                model[key] = mask
    expected = sum(record["positions"] for record in records)
    if sum(mask.bit_count() for mask in model.values()) != expected:
        raise ValueError("The INIT frame count differs from the verified transfers")
    return windows, masks, model


def audit(positions, frames, model):
    counts = Counter()
    seen = set()
    with gzip.open(positions, "rt") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            frame = int(row["frame"], 16)
            if frame >> 23 != BLOCK_TYPES["BLOCK_RAM"]:
                continue
            word = int(row["word"])
            key = frame, word
            if frame not in frames or not 0 <= word < FRAME_WORDS or key in seen:
                raise ValueError("The ledger contains an unexpected block-RAM frame word")
            seen.add(key)
            usable = data_mask(word)
            init = model.get(key, 0)
            controlled = int(row["controlled"], 16)
            if init & ~controlled:
                raise ValueError("The device ledger is missing verified RAM initialization fields")
            observed = int(row["vivado_set"], 16) | int(row["open_set"], 16)
            remaining = usable & ~(init | observed | controlled | int(row["open_assigned"], 16)
                                   | int(row["vivado_corroborated"], 16))
            category = "within_tile_windows" if key in model else "outside_tile_windows"
            counts[f"unobserved_{category}"] += remaining.bit_count()
            counts[f"set_outside_init_{category}"] += (usable & ~init & observed).bit_count()
            counts["verified_init_and_initp"] += init.bit_count()
            counts["addressable_data"] += usable.bit_count()
    if len(seen) != len(frames) * FRAME_WORDS or not model.keys() <= seen:
        raise ValueError("The ledger is missing block-RAM frame words")
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("device_positions", type=Path)
    parser.add_argument("transfers", type=Path, nargs=2, metavar=("BATCH1", "BATCH2"))
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    root = xc7target.database(args.openxc7)
    layout = root / PART / "part.yaml"
    _, ranges = read_part_layout(layout)
    frames = {start + offset for start, size in ranges if start >> 23 == BLOCK_TYPES["BLOCK_RAM"] for offset in range(size)}
    windows, masks, model = init_windows(Database(str(root), PART), args.transfers)
    counts = audit(args.device_positions, frames, model)
    with gzip.open(args.device_positions, "rb") as source:
        ledger_sha256 = file_digest(source, "sha256").hexdigest()
    report = {"part": PART, "scope": "Addressable block-RAM frame data and verified initialization fields",
              "status": "block-ram-frame-coverage-audited", "positions": counts, "frame_count": len(frames),
              "tile_windows": len(windows), "init_data_masks_by_relative_word": {word: f"{mask:08x}" for word, mask in masks.items()},
              "device_position_ledger_sha256": ledger_sha256, "part_yaml_sha256": digest(layout),
              "input_transfers_sha256": {record.name: digest(record) for record in args.transfers}}
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
