#!/usr/bin/env python3
"""Predict frame changes from fixed-route PIPs and audit each resulting stream."""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
import re
import subprocess

from prjxray.db import Database

from compare_fasm_replay import coordinate, position, route_counts
from lut_bank import PART, digest
from verify_lut_sweep import decode_bits
from verify_ram_reference import compact_masks
import xc7target


PIP = re.compile(r"([^/]+)/([^.]+)\.(.+?)(?:<<->>|<->|->>|->)(.+)")


def read_cases(run):
    with (run / "cases.tsv").open() as source:
        cases = list(csv.DictReader(source, delimiter="\t"))
    if (not cases or len({row["case"] for row in cases}) != len(cases)
            or len({(row["net"], row["mux_wire"]) for row in cases}) != 1
            or len({row["selected_pip"] for row in cases}) != len(cases)):
        raise ValueError("Expected unique cases for the same selected net and mux")
    return cases


def read_pips(run, case):
    return set((run / f"{case}-pips.txt").read_text().splitlines())


def read_features(ledger):
    assignments = {}
    with ledger.open() as source:
        for row in csv.DictReader(source, delimiter="\t"):
            assignments[row["feature"], int(row["index"])] = {
                coordinate(coord): value == "1"
                for coord, value in (item.split("=") for item in row["frame_bits"].split(";") if item)
            }
    return assignments


def pip_assignment(grid, pip):
    match = PIP.fullmatch(pip)
    if match is None:
        raise ValueError(f"Unsupported directional PIP {pip}")
    tile, tile_type, src, dst = match.groups()
    info = grid.gridinfo_at_tilename(tile)
    if info.tile_type != tile_type:
        raise ValueError(f"Inconsistent tile type for {pip}")
    mapper = grid.get_tile_segbits_at_tilename(tile)
    assignments = {
        (f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32): bit.isset
        for _, bit in mapper.feature_to_bits(info.bits, f"{tile_type}.{dst}.{src}")
    }
    return (f"{tile}.{dst}.{src}", 0), assignments


def desired_bits(features, edited):
    values = defaultdict(set)
    for assignments in features.values():
        for coord, value in assignments.items():
            if coord in edited:
                values[coord].add(value)
    conflicts = sorted(coord for coord, variants in values.items() if len(variants) > 1)
    if conflicts:
        raise ValueError(f"Conflicting feature assignments at {position(conflicts[0])}")
    return {coord: values[coord] == {True} for coord in edited}


def predict(run, ledger, grid, read, source_stream):
    baseline = read(run / "baseline.bit")
    if baseline != read(source_stream):
        raise ValueError("The directed-routing baseline differs from the verified replay")

    base_pips = read_pips(run, "baseline")
    base_features = read_features(ledger)
    cases = []
    for row in read_cases(run):
        case, selected = row["case"], row["selected_pip"]
        pips = read_pips(run, case)
        if selected not in pips - base_pips:
            raise ValueError(f"The selected PIP was not added in {case}")
        removed = dict(pip_assignment(grid, pip) for pip in sorted(base_pips - pips))
        added = dict(pip_assignment(grid, pip) for pip in sorted(pips - base_pips))
        for key, assignments in removed.items():
            if base_features.get(key) != assignments:
                raise ValueError(f"Build ledger assignment differs for removed PIP {key}")
        edited = set().union(*(coords.keys() for coords in (*removed.values(), *added.values())))
        before = desired_bits(base_features, edited)
        if any(value != (coord in baseline) for coord, value in before.items()):
            raise ValueError(f"Baseline assignment differs from measured frames in {case}")
        after_features = {key: values for key, values in base_features.items() if key not in removed}
        after_features.update(added)
        after = desired_bits(after_features, edited)
        selected_key, selected_assignments = pip_assignment(grid, selected)
        changes = {position(coord): int(value) for coord, value in sorted(after.items())
                   if value != before[coord]}
        if not changes or not any(position(coord) in changes for coord in selected_assignments):
            raise ValueError(f"No change on the selected mux for {case}")
        cases.append({
            **row, "changes": changes,
            "selected_feature": selected_key[0],
            "selected_feature_assignments": {position(coord): int(value)
                                             for coord, value in sorted(selected_assignments.items())},
            "removed_pips": sorted(base_pips - pips), "added_pips": sorted(pips - base_pips),
            "pips_sha256": digest(run / f"{case}-pips.txt"),
        })
    return cases, baseline


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("predict", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("build", type=Path)
    parser.add_argument("replay", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    run, replay = args.run, args.replay
    root = args.openxc7 / "share/prjxray-db"
    part = root / xc7target.family(PART) / PART / "part.yaml"
    ledger = args.build / "feature-ledger.tsv"
    grid = Database(str(part.parent.parent), PART).grid()

    def read(path):
        return decode_bits(args.openxc7 / "bin/bitread", part, path)

    cases, baseline = predict(run, ledger, grid, read, replay / "replay.bit")
    prediction = {
        "part": PART, "vivado": "2026.2", "vivado_build": "6713330",
        "prjxray_db": subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD"], text=True).strip(),
        "checkpoint_sha256": digest(replay / "replay.dcp"),
        "build_feature_ledger_sha256": digest(ledger),
        "frame_decoder_part_yaml_sha256": digest(part),
        "driver_sha256": digest(Path(__file__).with_name("directed_route_sweep.tcl")),
        "pips_baseline_sha256": digest(run / "baseline-pips.txt"),
        "baseline_bitstream_sha256": digest(run / "baseline.bit"),
        "cases_sha256": digest(run / "cases.tsv"),
        "cases": cases,
    }
    saved = run / "directed-route-prediction.json"
    if args.command == "predict":
        saved.write_text(json.dumps(prediction, indent=2, sort_keys=True) + "\n")
        print(f"Predicted {len(cases)} routing variants from PIPs and baseline frames")
        return
    if prediction != json.loads(saved.read_text()):
        raise ValueError("Inputs changed since the routing prediction was recorded")

    controlled = set()
    mux_positions = set()
    hashes = {}
    routes = {"baseline": route_counts(run / "baseline-route.rpt", fixed=True)}
    for row in cases:
        case = row["case"]
        changes = {coordinate(coord) for coord in row["changes"]}
        stream = run / f"{case}.bit"
        residual = read(stream) ^ baseline ^ changes
        if residual:
            examples = ", ".join(position(coord) for coord in sorted(residual)[:8])
            raise ValueError(f"{case} has {len(residual)} unexplained frame differences, including {examples}")
        controlled.update(changes)
        mux_positions.update(changes.intersection(map(coordinate, row["selected_feature_assignments"])))
        hashes[case] = digest(stream)
        routes[case] = route_counts(run / f"{case}-route.rpt", fixed=True)

    report = {
        **prediction,
        "status": "controlled-routing-verified",
        "scope": "Changed PIPs on one fixed-endpoint routed net, with other nets fixed",
        "prediction_sha256": digest(saved),
        "positions": len(controlled),
        "selected_mux_positions": sorted(map(position, mux_positions)),
        "controlled_frame_masks": compact_masks(controlled),
        "bitstreams_sha256": hashes,
        "route_counts": routes,
        "verification": "exact-decoded-frame-data-match",
    }
    (run / "directed-route-verification.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"Verified {len(cases)} routes at {len(controlled)} positions, including {len(mux_positions)} mux positions")


if __name__ == "__main__":
    main()
