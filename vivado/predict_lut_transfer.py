#!/usr/bin/env python3
"""Predict a relocated Basys 3 LUT2 mapping from a verified site and tile geometry."""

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


def make_prediction(mapping_bytes, tilegrid_bytes, target_site):
    mapping = json.loads(mapping_bytes)
    grid = json.loads(tilegrid_bytes)
    source_site = mapping["site"]
    if target_site == source_site:
        raise ValueError("Choose a different physical site for the transfer check")
    if (mapping["part"], mapping["feature"], mapping["bel"]) != (
        "xc7a35tcpg236-1", "LUT2.INIT", "SLICEL.A6LUT"
    ):
        raise ValueError("Expected a Basys 3 LUT2 mapping for the SLICEL A6LUT BEL")
    source_tile, source_type, source_bits = find_site(grid, source_site)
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
    return {
        "part": mapping["part"],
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_mapping", type=Path)
    parser.add_argument("tilegrid", type=Path)
    parser.add_argument("site")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    prediction = make_prediction(
        args.source_mapping.read_bytes(), args.tilegrid.read_bytes(), args.site
    )
    with args.output.open("x") as output:
        json.dump(prediction, output, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
