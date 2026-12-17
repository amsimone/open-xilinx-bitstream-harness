#!/usr/bin/env python3
"""Verify the physical names of implicit interconnect switches in Vivado."""

import argparse
from collections import Counter
import csv
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text
import xc7target


def inputs(root, grid, tiles):
    result = {}
    for tile in sorted(tiles):
        kind = grid.gridinfo_at_tilename(tile).tile_type
        if kind not in ("INT_L", "INT_R"):
            raise ValueError(f"Expected an INT routing tile, got {tile}")
        table = root / f"ppips_{kind.lower()}.db"
        for line in table.read_text().splitlines():
            feature, upstream = line.split()
            _, destination, source = feature.split(".")
            result[tile, source, destination] = upstream
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--tiles", nargs="+")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    root = xc7target.database(args.openxc7)
    grid = Database(str(root), PART).grid()
    table = args.run / "choices.tsv"
    if args.phase == "prepare":
        if not args.tiles or len(set(args.tiles)) != len(args.tiles):
            parser.error("prepare requires distinct target tiles")
        args.run.mkdir(parents=True, exist_ok=True)
        with table.open("x", newline="") as stream:
            rows = csv.writer(stream, delimiter="\t", lineterminator="\n")
            for key, status in inputs(root, grid, args.tiles).items():
                rows.writerow((*key, status))
        return
    with table.open() as stream:
        rows = list(csv.reader(stream, delimiter="\t"))
    prepared = {(tile, source, destination): status for tile, source, destination, status in rows}
    if len(prepared) != len(rows) or inputs(root, grid, {key[0] for key in prepared}) != prepared:
        raise ValueError("The native queries differ from the pinned X-Ray implicit switch tables")
    native = args.run / "topology.tsv"
    observed = set()
    template_types = {}
    tiles = {}
    with native.open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            tile, source, destination = key = tuple(row[k] for k in ("tile", "source", "destination"))
            kind = grid.gridinfo_at_tilename(tile).tile_type
            expected = f"{tile}/{kind}.{source}->>{destination}"
            if row["upstream"] != prepared.get(key) or row["native_pips"] != expected or key in observed:
                raise ValueError(f"Unexpected native switch evidence at {expected}")
            observed.add(key)
            template_types[f"{kind}.{destination}.{source}"] = row["upstream"]
            tiles[tile] = grid.gridinfo_at_tilename(tile).bits[BlockType.CLB_IO_CLK].base_address >> 17
    if observed != prepared.keys():
        raise ValueError("Some implicit routing queries have no native evidence")
    record = {**TOOL, "part_yaml_sha256": digest(root / PART / "part.yaml"),
              "status": "implicit-routing-topology-verified",
              "physical_switches_observed": len(observed), "tile_clock_rows": tiles,
              "template_classes": Counter(template_types.values()), "templates": template_types,
              "fixture_sha256": digest(table), "native_topology_sha256": digest(native),
              "scope": "Physical Vivado PIP existence across clock rows for switches classified by X-Ray as implicit"}
    (args.run / "topology-verification.json").write_text(json_text(record))
    print(f"Verified {len(observed)} physical switches from {len(template_types)} implicit routing templates")


if __name__ == "__main__":
    main()
