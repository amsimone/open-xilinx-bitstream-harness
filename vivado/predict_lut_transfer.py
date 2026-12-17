#!/usr/bin/env python3
"""Predict a relocated LUT2 mapping from a verified site and tile geometry.

For a transfer to another part, pass the source part's tile grid with --source-tilegrid and the
target part with --target-part. The tile-relative masks move by the difference in tile base address
and word offset between the source and target tiles."""

import argparse
from hashlib import sha256
import json
from pathlib import Path


def find_site(grid, site):
    for name, tile in grid.items():
        if site in tile.get("sites", {}):
            if tile["sites"][site] != "SLICEL":
                raise ValueError(f"{site} is not a SLICEL")
            return name, tile["type"], tile["bits"]["CLB_IO_CLK"]
    raise ValueError(f"Site {site} is absent from the tile grid")


def make_prediction(mapping_bytes, tilegrid_bytes, target_site, source_tilegrid_bytes=None, target_part=None):
    mapping = json.loads(mapping_bytes)
    grid = json.loads(tilegrid_bytes)
    source_grid = json.loads(source_tilegrid_bytes) if source_tilegrid_bytes else grid
    target_part = target_part or mapping["part"]
    source_site = mapping["site"]
    if target_part == mapping["part"] and target_site == source_site:
        raise ValueError("Choose a different physical site for the transfer check")
    if (mapping["feature"], mapping["bel"]) != ("LUT2.INIT", "SLICEL.A6LUT"):
        raise ValueError("Expected a LUT2 mapping for the SLICEL A6LUT BEL")
    source_tile, source_type, source_bits = find_site(source_grid, source_site)
    target_tile, target_type, target_bits = find_site(grid, target_site)
    if source_type != target_type:
        raise ValueError("The source and destination must have the same tile type")
    frame_delta = int(target_bits["baseaddr"], 16) - int(source_bits["baseaddr"], 16)
    word_delta = target_bits["offset"] - source_bits["offset"]
    entries = mapping["entries"]
    for entry in entries:
        for word in entry["words"]:
            word["frame"] = f"0x{int(word['frame'], 16) + frame_delta:08x}"
            word["word"] += word_delta
    prediction = {
        "part": target_part,
        "source_site": source_site,
        "site": target_site,
        "source_tile": source_tile,
        "target_tile": target_tile,
        "tile_type": target_type,
        "bel": mapping["bel"],
        "source_mapping_sha256": sha256(mapping_bytes).hexdigest(),
        "tilegrid_sha256": sha256(tilegrid_bytes).hexdigest(),
        "entries": entries,
    }
    if source_tilegrid_bytes:
        prediction["source_part"] = mapping["part"]
        prediction["source_tilegrid_sha256"] = sha256(source_tilegrid_bytes).hexdigest()
    if "input_pin_map" in mapping:
        prediction["input_pin_map"] = mapping["input_pin_map"]
    return prediction


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_mapping", type=Path)
    parser.add_argument("tilegrid", type=Path)
    parser.add_argument("site")
    parser.add_argument("output", type=Path)
    parser.add_argument("--source-tilegrid", type=Path, help="the source part's tile grid, for a cross-part transfer")
    parser.add_argument("--target-part", help="the target part, for a cross-part transfer")
    args = parser.parse_args()
    prediction = make_prediction(
        args.source_mapping.read_bytes(), args.tilegrid.read_bytes(), args.site,
        args.source_tilegrid.read_bytes() if args.source_tilegrid else None, args.target_part,
    )
    with args.output.open("x") as output:
        json.dump(prediction, output, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
