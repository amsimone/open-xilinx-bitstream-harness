#!/usr/bin/env python3
"""Predict and verify full-frame changes from independent input-mux route variants."""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
import subprocess

from prjxray.db import Database

from compare_fasm_replay import coordinate, position, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_directed_routes import desired_bits, pip_assignment
from verify_ram_reference import compact_masks


def table(path):
    with path.open() as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def changed_fields(grid, baseline, old_pips, new_pips):
    changed = old_pips ^ new_pips
    mapped = dict(pip_assignment(grid, pip) for pip in sorted(changed))
    edited = set().union(*(item.keys() for item in mapped.values()))
    tiles = {pip.split("/", 1)[0] for pip in changed}
    prior, after = {}, {}
    for pip in old_pips | new_pips:
        if pip.split("/", 1)[0] not in tiles:
            continue
        try:
            key, values = pip_assignment(grid, pip)
        except (ValueError, KeyError):
            # Changed PIPs were mapped above. An unchanged resource has no
            # predicted effect of its own on the complete-frame comparison.
            continue
        if pip in old_pips:
            prior[key] = values
        if pip in new_pips:
            after[key] = values
    before = desired_bits(prior, edited)
    if any((coord in baseline) != value for coord, value in before.items()):
        raise ValueError("The baseline frame state disagrees with the active Project X-Ray PIPs")
    updated = desired_bits(after, edited)
    return {coord: value for coord, value in updated.items() if value != before[coord]}


def predictions(grid, baseline, source, run):
    targets = table(source / "targets.tsv")
    baseline_muxes = {row["net"]: row["mux_pip"] for row in targets}
    if len(baseline_muxes) != len(targets):
        raise ValueError("An IMUX target net is repeated")
    scopes = defaultdict(int)
    for row in targets:
        scopes[row["orientation"], int(row["row"])] += 1
    old_pips = set((run / "baseline-pips.txt").read_text().splitlines())
    if set(baseline_muxes.values()) - old_pips:
        raise ValueError("The recorded baseline mux choices are absent")
    by_case = defaultdict(list)
    used = defaultdict(set)
    for row in table(run / "selected.tsv"):
        if (baseline_muxes.get(row["net"]) != row["baseline_pip"]
                or row["selected_pip"] in used[row["net"]]):
            raise ValueError(f"Unexpected or repeated route choice for {row['net']}")
        used[row["net"]].add(row["selected_pip"])
        by_case[row["case"]].append(row)
    attempts = table(run / "attempts.tsv")
    attempts_by_case = defaultdict(dict)
    for row in attempts:
        case, net, status = row["case"], row["net"], row["result"]
        if net in attempts_by_case[case] or status not in {"selected", "no-alternate"}:
            raise ValueError(f"Invalid route attempt for {net} in {case}")
        attempts_by_case[case][net] = status

    cases = {}
    for case, selection in sorted(by_case.items()):
        if attempts_by_case[case].keys() != baseline_muxes.keys():
            raise ValueError(f"Missing a target routing attempt in {case}")
        if {row["net"] for row in selection} != {net for net, status in attempts_by_case[case].items()
                                                if status == "selected"}:
            raise ValueError(f"Route selections disagree with the attempt report in {case}")
        pips_file = run / f"{case}-pips.txt"
        all_pips = set(pips_file.read_text().splitlines())
        changes = changed_fields(grid, baseline, old_pips, all_pips)
        changed_muxes = set()
        for row in selection:
            old, new = row["baseline_pip"], row["selected_pip"]
            if old in all_pips or new not in all_pips - old_pips:
                raise ValueError(f"Wrong input mux state in {case} for {row['net']}")
            before, after = (pip_assignment(grid, choice)[1] for choice in (old, new))
            evidence = set(changes) & (before.keys() | after.keys())
            if not evidence:
                raise ValueError(f"No predicted physical input mux change for {row['net']}")
            changed_muxes.update(evidence)
        cases[case] = {
            "changed_positions": {position(coord): int(bit) for coord, bit in sorted(changes.items())},
            "selected_mux_positions": sorted(map(position, changed_muxes)),
            "selections": len(selection), "attempts": len(attempts_by_case[case]),
            "checkpoint_sha256": digest(run / f"{case}.dcp"),
            "pips_sha256": digest(pips_file),
        }
    if not cases:
        raise ValueError("No implemented route variants")
    return {
        **TOOL, "scope": "Point-to-point fabric routes to fixed IMUX endpoints",
        "targets": len(targets), "targets_by_orientation_and_row": {f"{side}{row}": count
                                                                    for (side, row), count in sorted(scopes.items())},
        "source_sha256": {name: digest(source / name) for name in ("baseline.dcp", "baseline.bit", "targets.tsv",
                                                                  "imux_bank.v", "placements.tsv")},
        "route_evidence_sha256": {name: digest(run / name) for name in ("baseline-pips.txt", "selected.tsv",
                                                                      "attempts.tsv")},
        "cases": cases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("predict", "verify"))
    parser.add_argument("source", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    part = args.openxc7 / "share/prjxray-db/artix7" / PART / "part.yaml"
    grid = Database(str(part.parent.parent), PART).grid()
    baseline = read_stream(args.openxc7, part, args.source / "baseline.bit")
    plan = predictions(grid, baseline, args.source, args.run)
    plan["part_yaml_sha256"] = digest(part)
    driver = args.run / "driver.tcl"
    plan["driver_sha256"] = digest(driver if driver.is_file() else Path(__file__).with_name("imux_bank_routes.tcl"))
    repair = args.run / "repair-driver.tcl"
    if repair.is_file():
        plan["repair_driver_sha256"] = digest(repair)
    prior = args.run / "prior-selected.tsv"
    if prior.is_file():
        old = table(prior)
        last = max(row["case"] for row in old)
        earlier = {(row["net"], row["selected_pip"]) for row in old}
        later = {(row["net"], row["selected_pip"]) for row in table(args.run / "selected.tsv") if row["case"] > last}
        if earlier & later:
            raise ValueError("A resumed IMUX round repeated an earlier choice")
        plan["prior_selected_sha256"] = digest(prior)
        prior_frames = args.run / "prior-frame-predictions.json"
        if prior_frames.is_file():
            saved = json.loads(prior_frames.read_text())["cases"]
            if any(case != saved[name] for name, case in plan["cases"].items() if name <= last):
                raise ValueError("A previously generated bitstream has different frame predictions")
            plan["prior_frame_prediction_sha256"] = digest(prior_frames)
    cases = args.run / "cases.txt"
    manifest = args.run / "predictions.json"
    if args.phase == "predict":
        manifest.write_text(json_text(plan))
        cases.write_text("".join(f"{name}\n" for name in plan["cases"]))
        print(f"Predicted {sum(case['selections'] for case in plan['cases'].values())} selected input mux changes")
        return
    if plan != json.loads(manifest.read_text()) or cases.read_text().splitlines() != list(plan["cases"]):
        raise ValueError("The saved route and frame predictions changed")
    mask = set()
    for name, case in plan["cases"].items():
        stream = args.run / f"{name}.bit"
        observed = read_stream(args.openxc7, part, stream)
        delta = {coordinate(coord): value for coord, value in case["changed_positions"].items()}
        unexplained = (baseline ^ observed) ^ delta.keys()
        if unexplained or any((coord in observed) != bool(value) for coord, value in delta.items()):
            first = position(min(unexplained)) if unexplained else "predicted polarity"
            raise ValueError(f"{name} differs at {len(unexplained)} frame positions, first {first}")
        mask.update(delta)
        case.update(bitstream_sha256=digest(stream), route_counts=route_counts(args.run / f"{name}-route.rpt"))
    muxes = {coord for case in plan["cases"].values() for coord in case["selected_mux_positions"]}
    report = {
        **plan, "status": "controlled-routing-verified", "positions": len(mask),
        "controlled_frame_masks": compact_masks(mask), "selected_mux_positions": sorted(muxes),
        "verification": "exact-decoded-frame-data-match", "prediction_sha256": digest(manifest),
        "source_driver_sha256": digest(Path(__file__).with_name("imux_bank_baseline.tcl")),
        "bitstream_driver_sha256": digest(Path(__file__).with_name("imux_bank_bitstreams.tcl")),
        "prjxray_db": subprocess.check_output(["git", "-C", part.parent.parent, "rev-parse", "HEAD"],
                                               text=True).strip(),
    }
    (args.run / "imux-verification.json").write_text(json_text(report))
    print(f"Verified {len(plan['cases'])} grouped route variants at {len(mask)} positions, including {len(muxes)} IMUX positions")


if __name__ == "__main__":
    main()
