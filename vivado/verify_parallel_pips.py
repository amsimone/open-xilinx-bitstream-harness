#!/usr/bin/env python3
"""Verify a Vivado replay rebuilt with explicitly selected parallel PIPs."""

import argparse
import csv
import json
from pathlib import Path
import re

from compare_fasm_replay import route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
import xc7target


def endpoints(pip):
    match = re.fullmatch(r"([^/]+)/([^.]+)\.(.+?)(<<->>|<->|->>|->)(.+)", pip)
    if match is None:
        raise ValueError(f"Unrecognized device PIP {pip}")
    tile, kind, first, _, second = match.groups()
    return tile, kind, frozenset((first, second))


def read_pips(path):
    with path.open() as source:
        rows = csv.DictReader(source, delimiter="\t")
        if rows.fieldnames != ["net", "pip"]:
            raise ValueError(f"Unexpected target PIP table {path}")
        return {(row["net"], row["pip"]) for row in rows}


def verify_pips(run):
    original, control, edited = (read_pips(run / f"{name}-target-pips.tsv")
                                 for name in ("original", "control", "updated"))
    if original != control:
        raise ValueError("The unedited checkpoint changed an affected net")
    before, after = original - edited, edited - original
    with (run / "edits.tsv").open() as source:
        plans = csv.DictReader(source, delimiter="\t")
        if plans.fieldnames != ["net", "original", "replacement"]:
            raise ValueError("Unexpected physical PIP replacement table")
        edits = list(plans)
    selected = []
    for row in edits:
        net = row["net"]
        old, = (pip for owner, pip in before if owner == net and endpoints(pip) == endpoints(row["original"]))
        new, = (pip for owner, pip in after if owner == net and endpoints(pip) == endpoints(row["replacement"]))
        before.remove((net, old))
        after.remove((net, new))
        selected.append({"net": net, "removed_pip": old, "added_pip": new})
    if not selected or before or after:
        raise ValueError("The affected nets contain unexpected physical PIP changes")
    return selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original_replay", type=Path)
    parser.add_argument("experiment", type=Path)
    parser.add_argument("corrected_replay", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    replay, experiment = args.original_replay.resolve(strict=True), args.experiment.resolve(strict=True)
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    original_summary = json.loads((replay / "replay-verification.json").read_text())
    if original_summary["vivado_replay_bitstream_sha256"] != digest(replay / "replay.bit"):
        raise ValueError("The unedited bitstream differs from the original replay evidence")
    expected = (dict.fromkeys(original_summary["unresolved_open_only_positions"], 1)
                | dict.fromkeys(original_summary["unresolved_replay_only_positions"], 0))
    if not expected:
        raise ValueError("The original replay has no unresolved positions to recheck")

    original = read_stream(args.openxc7, part, replay / "replay.bit")
    control = read_stream(args.openxc7, part, experiment / "control.bit")
    updated = read_stream(args.openxc7, part, experiment / "updated.bit")
    if original != control:
        raise ValueError(f"The unedited checkpoint round trip changed the frame data: {to_absolute(changes(original, control))}")
    delta = to_absolute(changes(control, updated))
    if delta != expected:
        raise ValueError(f"The PIP replacement changed unexpected frame data: {delta}, expected {expected}")
    counts = route_counts(experiment / "updated-route-status.rpt", fixed=True)
    if counts != original_summary["vivado_replay_routes"]:
        raise ValueError("The PIP replacement changed the replay routing counts")
    edits = verify_pips(experiment)
    record = {**TOOL, "scope": "Replacement of physical switches that connect the same nodes in the original replay",
              "build_seed": original_summary["build_seed"], "replacements": edits,
              "complete_signed_frame_delta": delta, "unchanged_round_trip_frame_differences": 0,
              "route_counts": counts, "part_yaml_sha256": digest(part),
              "original_replay_bitstream_sha256": digest(replay / "replay.bit"),
              "original_replay_checkpoint_sha256": digest(replay / "replay.dcp"),
              "original_replay_report_sha256": digest(replay / "replay-verification.json"),
              "artifacts_sha256": {name: digest(experiment / name) for name in (
                  "edits.tsv", "original-target-pips.tsv", "control-target-pips.tsv", "updated-target-pips.tsv",
                  "control.dcp", "updated.dcp", "control.bit", "updated.bit", "updated-route-status.rpt")}}
    output = args.corrected_replay
    output.mkdir()
    (output / "physical-pip-verification.json").write_text(json_text(record))
    for name in ("replay.v", "replay.tcl", "fasm2bels-local.patch", "pudc.fasm", "pudc.bit", "vivado-console.log"):
        (output / name).symlink_to(replay / name)
    for source, name in (("updated.dcp", "replay.dcp"), ("updated.bit", "replay.bit"),
                         ("updated-route-status.rpt", "route-status.rpt")):
        (output / name).symlink_to(experiment / source)
    print(f"Verified {len(edits)} physical PIP changes and {len(delta)} signed frame differences")


if __name__ == "__main__":
    main()
