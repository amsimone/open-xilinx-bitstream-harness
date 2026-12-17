#!/usr/bin/env python3
"""Verify an unedited checkpoint and predict complete changes from constant route detours."""

import argparse
import json
from pathlib import Path

from prjxray.db import Database

from compare_fasm_replay import coordinate, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_imux_bank import changed_fields, routing_assignment, table
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


def plans(path):
    switches = table(path)
    removed = {row["original"] for row in switches}
    added = {pip for row in switches for pip in row["replacement"].split()}
    if not removed or removed & added or len(removed) != len(switches):
        raise ValueError("Each detour must replace a distinct direct constant route")
    return removed, added


def verified_choices(grid, delta, added):
    named, implicit = [], []
    for pip in sorted(added):
        (name, _), fields = routing_assignment(grid, pip)
        tile, feature = name.split(".", 1)
        kind = grid.gridinfo_at_tilename(tile).tile_type
        entry = {"tile": tile, "feature": f"{kind}.{feature}"}
        if fields:
            if fields.keys() & delta.keys():
                named.append(entry)
        else:
            implicit.append(entry)
    return named, implicit


def verify(run, reference, toolchain, part, baseline, prediction):
    decoded = {label: read_stream(toolchain, part, run / f"{label}.bit") for label in ("control", "detour")}
    if baseline != decoded["control"]:
        raise ValueError("The unchanged checkpoint round trip differs from the original frame data")
    pips = {label: set((run / f"{label}-pips.txt").read_text().splitlines()) for label in decoded}
    removed, added = (set(prediction[f"{change}_pips"]) for change in ("removed", "added"))
    if pips["control"] - pips["detour"] != removed or pips["detour"] - pips["control"] != added:
        raise ValueError("The native power-net PIP changes differ from the detour plan")
    delta = to_absolute(changes(decoded["control"], decoded["detour"]))
    if delta != prediction["signed_frame_delta"]:
        actual = delta.items() - prediction["signed_frame_delta"].items()
        missing = prediction["signed_frame_delta"].items() - delta.items()
        raise ValueError(f"The detour has unexpected frame changes {sorted(actual)} and missing changes {sorted(missing)}")
    pips_sha = {label: digest(run / f"{label}-pips.txt") for label in decoded}
    counts = {label: route_counts(run / f"{label}-route-status.rpt") for label in decoded}
    return {**TOOL, "status": "controlled-routing-verified", "verification": "exact-decoded-frame-data-match",
            "scope": "Physical constant routes and complete signed frame differences",
            "controlled_frame_masks": compact_masks(coordinate(coord) for coord in delta),
            "positions": len(delta), "original_bitstream_sha256": digest(reference),
            "native_control_bitstream_sha256": digest(run / "control.bit"),
            "part_yaml_sha256": digest(part), "native_pips_sha256": pips_sha,
            "driver_sha256": digest(Path(__file__)),
            "prediction_sha256": digest(run / "predictions.json"),
            "implicit_mux_choices": prediction["implicit_mux_choices"],
            "cases": {"detour": {"changed_positions": delta, "route_counts": counts,
                                 "selected_mux_choices": prediction["named_mux_choices"],
                                 "selections": len(prediction["named_mux_choices"]),
                                 "bitstream_sha256": digest(run / "detour.bit")}}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("predict", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    database = xc7target.database(args.openxc7)
    part = database / PART / "part.yaml"
    grid = Database(database, PART).grid()
    baseline = read_stream(args.openxc7, part, args.reference)
    plan = args.run / "switches.tsv"
    removed, added = plans(plan)
    delta, lut_changes = changed_fields(grid, baseline, removed, added)
    if lut_changes:
        raise ValueError("The detours must preserve LUT INIT")
    named, implicit = verified_choices(grid, delta, added)
    prediction = {"switches_sha256": digest(plan), "removed_pips": sorted(removed), "added_pips": sorted(added),
                  "signed_frame_delta": to_absolute(delta), "named_mux_choices": named, "implicit_mux_choices": implicit}
    saved = args.run / "predictions.json"
    if args.phase == "predict":
        saved.write_text(json_text(prediction))
    else:
        if json.loads(saved.read_text()) != prediction:
            raise ValueError("The recomputed constant routing predictions differ")
        print(json_text(verify(args.run, args.reference, args.openxc7, part, baseline, prediction)), end="")


if __name__ == "__main__":
    main()
