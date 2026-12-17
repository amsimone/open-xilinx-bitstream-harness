#!/usr/bin/env python3
"""Rank input-mux choices by the unchecked frame positions they can exercise."""

import argparse
from collections import defaultdict
import csv
import gzip
from hashlib import file_digest
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from lut_bank import PART
from verify_directed_routes import PIP, pip_assignment
import xc7target


def ledger_masks(path):
    with gzip.open(path, "rt") as source:
        return {
            (row["frame"], int(row["word"])): (
                int(row["controlled"], 16) | int(row["vivado_corroborated"], 16),
                int(row["essential_without_role"], 16),
            )
            for row in csv.DictReader(source, delimiter="\t")
        }


def possible_inputs(grid, tile):
    feature_inputs = defaultdict(list)
    mapper = grid.get_tile_segbits_at_tilename(tile)
    for feature in mapper.segbits[BlockType.CLB_IO_CLK]:
        _, mux, source = feature.split(".", 2)
        feature_inputs[mux].append(source)
    return feature_inputs


def score(before, after, masks):
    essential = 0
    unchecked = 0
    for coord in before.keys() | after.keys():
        if before.get(coord, False) == after.get(coord, False):
            continue
        frame, word, bit = coord
        accepted, unresolved = masks[frame, word]
        flag = 1 << bit
        essential += bool(unresolved & flag)
        unchecked += not bool(accepted & flag)
    return essential, unchecked


def rank_choices(grid, targets, masks, unverified=None):
    inputs_by_type = {}
    for target in targets:
        baseline = target["mux_pip"]
        match = PIP.fullmatch(baseline)
        if match is None:
            raise ValueError(f"Unsupported baseline PIP {baseline}")
        tile, tile_type, original, mux = match.groups()
        if target["mux"] != f"{tile}/{mux}":
            raise ValueError(f"Baseline PIP does not end at {target['mux']}")
        if tile_type not in inputs_by_type:
            inputs_by_type[tile_type] = possible_inputs(grid, tile)
        before = pip_assignment(grid, baseline)[1]
        options = []
        for source in inputs_by_type[tile_type][mux]:
            if source == original:
                continue
            if unverified is not None and f"{tile_type}.{mux}.{source}" not in unverified:
                continue
            after = pip_assignment(grid, f"{tile}/{tile_type}.{source}->>{mux}")[1]
            essential, unchecked = score(before, after, masks)
            options.append((-essential, -unchecked, source))
        for essential, unchecked, source in sorted(options):
            yield target["net"], source, -essential, -unchecked


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("targets", type=Path)
    parser.add_argument("device_positions", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--unverified-templates", type=Path, metavar="INT_ROUTING_TEMPLATES",
                        help="rank choices that have neither a fixed replay nor a controlled comparison")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    db = Database(str(xc7target.database(args.openxc7)), PART)
    with args.targets.open() as source:
        targets = list(csv.DictReader(source, delimiter="\t"))
    unverified = None
    if args.unverified_templates:
        with args.unverified_templates.open() as source:
            unverified = {row["feature"] for row in csv.DictReader(source, delimiter="\t")
                          if row["upstream_mapping"] == "named" and not int(row["replayed_tiles"])
                          and not int(row.get("controlled_tiles", 0))}
    ranks = list(rank_choices(db.grid(), targets, ledger_masks(args.device_positions), unverified))
    if not ranks:
        raise ValueError("No mapped IMUX choices in the target table")
    with gzip.open(args.device_positions, "rb") as source:
        ledger_sha256 = file_digest(source, "sha256").hexdigest()
    with args.output.open("x", newline="") as stream:
        stream.write(f"device_positions_sha256\t{ledger_sha256}\n")
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("net", "input_wire", "essential_positions", "unchecked_positions"))
        writer.writerows(ranks)
    print(f"Ranked {len(ranks)} candidate input mux choices at {len(targets)} fixed targets")


if __name__ == "__main__":
    main()
