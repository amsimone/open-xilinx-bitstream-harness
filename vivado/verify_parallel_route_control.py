#!/usr/bin/env python3
"""Verify a controlled replacement of parallel directed interconnect PIPs."""

import argparse
import json
from pathlib import Path

from prjxray.db import Database

from compare_fasm_replay import route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_directed_routes import desired_bits, pip_assignment
from verify_io_differential_slots import changes, to_absolute
from verify_parallel_pips import verify_pips
from verify_ram_reference import compact_masks
import xc7target


def prediction(grid, plan):
    previous, requested = zip(*(line.split("\t") for line in plan.read_text().splitlines()), strict=True)
    before = dict(pip_assignment(grid, pip) for pip in previous)
    after = dict(pip_assignment(grid, pip) for pip in requested)
    positions = set().union(*(fields.keys() for fields in (*before.values(), *after.values())))
    old, new = desired_bits(before, positions), desired_bits(after, positions)
    delta = {coord: value for coord, value in new.items() if value != old[coord]}
    if not delta:
        raise ValueError("The two physical PIP selections lack a distinguishing field change")
    return previous, requested, delta


def mux_choice(grid, pip):
    (name, _), _ = pip_assignment(grid, pip)
    tile, feature = name.split(".", 1)
    kind = grid.gridinfo_at_tilename(tile).tile_type
    return {"tile": tile, "feature": f"{kind}.{feature}"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("predict", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--reference", type=Path, help="Native bitstream from the original routed checkpoint")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    database = xc7target.database(args.openxc7)
    part = database / PART / "part.yaml"
    grid = Database(database, PART).grid()
    run = args.run
    plan = run / "plan.tsv"
    old, new, expected = prediction(grid, plan)
    sealed = {"signed_frame_delta": to_absolute(expected), "plan_sha256": digest(plan)}
    prediction_file = run / "predictions.json"
    if args.phase == "predict":
        prediction_file.write_text(json_text(sealed))
        return
    if args.reference is None or json.loads(prediction_file.read_text()) != sealed:
        raise ValueError("Verification needs the original native bitstream and matching sealed predictions")
    native_edits = verify_pips(run)
    if {(edit["removed_pip"], edit["added_pip"]) for edit in native_edits} != set(zip(old, new, strict=True)):
        raise ValueError("The native physical PIP replacements differ from the plan")
    read = lambda path: read_stream(args.openxc7, part, path)
    control = read(run / "control.bit")
    if read(args.reference) != control:
        raise ValueError("The unedited checkpoint round trip changed the decoded frame data")
    actual = to_absolute(changes(control, read(run / "updated.bit")))
    if actual != sealed["signed_frame_delta"]:
        raise ValueError(f"Unexpected frame changes: {actual} instead of {sealed['signed_frame_delta']}")
    counts = route_counts(run / "updated-route-status.rpt")
    if counts != route_counts(run / "control-route-status.rpt"):
        raise ValueError("Replacing the physical PIP changed the routing counts")
    record = {**TOOL, "status": "controlled-routing-verified", "verification": "exact-decoded-frame-data-match",
              "scope": "Explicit physical switches between the same routed nodes", "positions": len(expected),
              "controlled_frame_masks": compact_masks(expected), "driver_sha256": digest(Path(__file__)),
              "prediction_sha256": digest(prediction_file), "part_yaml_sha256": digest(part),
              "original_bitstream_sha256": digest(args.reference), "edits": native_edits,
              "artifacts_sha256": {name: digest(run / name) for name in (
                  "control.bit", "control-target-pips.tsv", "original-target-pips.tsv", "updated-target-pips.tsv")},
              "cases": {"replacement": {"bitstream_sha256": digest(run / "updated.bit"), "route_counts": counts,
                                        "changed_positions": actual, "selections": len(new),
                                        "selected_mux_choices": [mux_choice(grid, pip) for pip in new],
                                        "baseline_mux_choices": [mux_choice(grid, pip) for pip in old]}}}
    print(json_text(record), end="")


if __name__ == "__main__":
    main()
