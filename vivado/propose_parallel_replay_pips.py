#!/usr/bin/env python3
"""Propose directed INT PIP replacements that explain a replay's frame differences."""

import argparse
import json
from pathlib import Path

from prjxray.db import Database

from compare_fasm_replay import coordinate
from lut_bank import PART, digest
from rank_imux_choices import possible_inputs
from slicem_wide_ram import read_stream
from verify_directed_routes import pip_assignment, read_features
import xc7target


def propose(grid, assignments, opened, native, unexplained):
    inputs = {}
    replacements = []
    explained = set()
    for (feature, index), expected in sorted(assignments.items()):
        if index or not feature.startswith(("INT_L_X", "INT_R_X")):
            continue
        # A field differs where the open choice sets a bit Vivado left clear, or clears one Vivado set.
        if not any(expected[coord] == unexplained[coord] for coord in expected.keys() & unexplained.keys()):
            continue
        tile, destination, source = feature.split(".")
        kind = tile.split("_X", 1)[0]
        if kind not in inputs:
            inputs[kind] = possible_inputs(grid, tile)
        requested = f"{tile}/{kind}.{source}->>{destination}"
        choices = []
        for other in inputs[kind][destination]:
            if other == source:
                continue
            original = f"{tile}/{kind}.{other}->>{destination}"
            _, previous = pip_assignment(grid, original)
            positions = previous.keys() | expected.keys()
            if any((coord in native) != previous.get(coord, False) or
                   (coord in opened) != expected.get(coord, False) for coord in positions):
                continue
            delta = {coord: expected.get(coord, False) for coord in positions
                     if previous.get(coord, False) != expected.get(coord, False)}
            if delta and delta.items() <= unexplained.items():
                choices.append((original, delta.keys()))
        if len(choices) > 1:
            raise ValueError(f"Multiple replay PIPs explain the field for {requested}")
        if choices:
            original, positions = choices[0]
            if explained & positions:
                raise ValueError(f"Replacement fields overlap at {requested}")
            explained.update(positions)
            replacements.append((original, requested))
    if explained != unexplained.keys():
        rest = sorted(unexplained.keys() - explained)
        raise ValueError(f"Directed INT replacements explain {len(explained)} of {len(unexplained)} differences; "
                         f"unexplained: {', '.join(f'{c}={unexplained[c]:d}' for c in rest[:12])}")
    return replacements


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("replay", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()

    database = xc7target.database(args.openxc7)
    part = database / PART / "part.yaml"
    manifest = json.loads((args.replay / "replay-verification.json").read_text())
    ledger = args.build / "feature-ledger.tsv"
    open_bitstream = args.build / "design.bit"
    replay_bitstream = args.replay / "replay.bit"
    for name, artifact in (("build_feature_ledger_sha256", ledger), ("open_bitstream_sha256", open_bitstream),
                           ("vivado_replay_bitstream_sha256", replay_bitstream), ("frame_decoder_part_yaml_sha256", part)):
        if digest(artifact) != manifest[name]:
            raise ValueError(f"The replay manifest does not match {artifact}")
    set_in_open = set(map(coordinate, manifest["unresolved_open_only_positions"]))
    set_in_native = set(map(coordinate, manifest["unresolved_replay_only_positions"]))
    if not (set_in_open or set_in_native) or set_in_open & set_in_native:
        raise ValueError("Expected nonempty, distinct signed frame differences")
    differences = dict.fromkeys(set_in_open, True) | dict.fromkeys(set_in_native, False)
    opened = read_stream(args.openxc7, part, open_bitstream)
    native = read_stream(args.openxc7, part, replay_bitstream)
    grid = Database(database, PART).grid()
    for old, new in propose(grid, read_features(ledger), opened, native, differences):
        print(f"{old}\t{new}")


if __name__ == "__main__":
    main()
