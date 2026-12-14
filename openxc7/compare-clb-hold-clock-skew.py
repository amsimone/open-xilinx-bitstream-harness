#!/usr/bin/env python3
"""Measure and check Basys 3 fixed-route hold skew by ordered clock-region pair."""

import argparse
from collections import Counter, defaultdict
import csv
import json
from math import ceil
from pathlib import Path
import re
from statistics import median

from fixed_route_timing import reference_delays
from prjxray_corrections import PART, digest


SLICE_ROW = re.compile(r"_SLICE_X\d+Y(\d+)_[ABCD]_FDRE$")


def requests(path):
    with path.open() as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def ordered_regions(row):
    match = [SLICE_ROW.search(row["vivado_" + key]) for key in ("launch", "capture")]
    if any(item is None for item in match):
        raise ValueError(f"Missing Basys 3 clock region for {row['case']}")
    launch, capture = (int(item[1]) // 50 for item in match)
    return "same" if launch == capture else f"{launch}-{capture}"


def train(directory):
    by_pair = defaultdict(list)
    native_reports = {}
    source = directory / "paths-request.tsv"
    native = {row["case"]: row for row in requests(directory / "paths.tsv") if row["check"] == "hold"}
    for row in requests(source):
        name = row["case"]
        if native[name]["corner"] != "Fast" or native[name]["endpoint"] != f"{row['vivado_capture']}/D":
            raise ValueError(f"Unexpected native hold path or corner for {name}")
        report = directory / "reports" / f"{name}-hold.rpt"
        components = reference_delays(report.read_text(), row["vivado_lut_pin"], "hold")
        by_pair[ordered_regions(row)].append(components["clock_path_skew"])
        native_reports[name] = digest(report)
    return {"part": PART, "scope": "Single-clock fast-corner CLB hold skew by ordered clock regions",
            "request_sha256": digest(source), "native_reports_sha256": native_reports,
            "skew_by_region_pair_ps": {key: median(values) for key, values in sorted(by_pair.items())},
            "samples_by_region_pair": {key: len(values) for key, values in sorted(by_pair.items())}}


def estimate(model, source, slack_plan):
    rules = json.loads(model.read_text())
    previous = json.loads(slack_plan.read_text())
    if rules["part"] != PART or previous["check"] != "hold" or previous["reference_artifacts_sha256"]["paths-request.tsv"] != digest(source):
        raise ValueError("Expected matching Basys 3 hold predictions and path requests")
    decisions = {}
    for row in requests(source):
        name = row["case"]
        raw = previous["predictions"][name]
        pair = ordered_regions(row)
        skew = rules["skew_by_region_pair_ps"].get(pair)
        adjusted = None if skew is None else raw["region_aware_routing"] + raw["open_clock_skew_ps"] - skew
        decisions[name] = {"region_pair": pair, "raw_slack_ps": raw["region_aware_routing"], "clock_skew_slack_ps": adjusted}
    return decisions


def metrics(reference, projected):
    pairs = list(zip(reference, projected, strict=True))
    errors = sorted(abs(a - b) for a, b in pairs)
    return {"median_abs_ps": median(errors), "p95_abs_ps": errors[ceil(len(errors) * .95) - 1],
            "max_abs_ps": errors[-1], "false_passes": sum(a < 0 <= b for a, b in pairs),
            "false_failures": sum(b < 0 <= a for a, b in pairs)}


def verify(frozen, empirical, native_file):
    plan = json.loads(frozen.read_text())
    guard = json.loads(empirical.read_text())
    native = json.loads(native_file.read_text())
    predictions, measured = plan["predictions"], native["results"]
    if (guard["hold_prediction_sha256"] != digest(frozen) or plan["check"] != "hold"
            or native["check"] != "hold" or native["constraint_ps"] != plan["added_hold_uncertainty_ps"]
            or predictions.keys() != measured.keys() or guard["rows"].keys() != measured.keys()):
        raise ValueError("The timing measurements differ from the frozen hold benchmark")
    observed = {case: values["reference_slack_ps"] for case, values in measured.items()}
    comparable = [case for case, row in predictions.items() if row["clock_skew_slack_ps"] is not None]
    decision_counts = Counter(row["decision"] for row in guard["rows"].values())
    outside = []
    false_passes, false_failures = [], []
    for case, row in guard["rows"].items():
        slack = predictions[case]["clock_skew_slack_ps"]
        if slack is None:
            expected = {"range_ps": None, "decision": "reference-check"}
        else:
            lower = slack - guard["margins_ps"]["overestimate"]
            upper = slack + guard["margins_ps"]["underestimate"]
            expected = {"range_ps": [lower, upper],
                        "decision": "pass" if lower >= 0 else "fail" if upper < 0 else "reference-check"}
            if not lower <= observed[case] <= upper:
                outside.append(case)
        if row != expected:
            raise ValueError(f"The measured hold guard differs from the frozen calculation for {case}")
        if row["decision"] == "pass" and observed[case] < 0:
            false_passes.append(case)
        if row["decision"] == "fail" and observed[case] >= 0:
            false_failures.append(case)
    methods = {key: metrics((observed[case] for case in comparable), (predictions[case][key] for case in comparable))
               for key in ("raw_slack_ps", "clock_skew_slack_ps")}
    return {"part": PART, "seed": plan["seed"], "native_fast_corner": "hold", "paths": len(observed),
            "modeled_paths": len(comparable), "native_failures": sum(value < 0 for value in observed.values()),
            "metrics": methods, "empirical_decisions": decision_counts, "outside_empirical_ranges": outside,
            "empirical_false_passes": false_passes, "empirical_false_failures": false_failures,
            "predictions_sha256": digest(frozen), "guard_sha256": digest(empirical), "reference_sha256": digest(native_file)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="phase", required=True)
    commands.add_parser("train").add_argument("directory", type=Path)
    for phase, fields in (("predict", ("model", "source", "slack_plan")),
                          ("verify", ("frozen", "empirical", "native_file"))):
        action = commands.add_parser(phase)
        for field in fields:
            action.add_argument(field, type=Path)
    args = parser.parse_args()
    if args.phase == "train":
        result = train(args.directory)
    elif args.phase == "predict":
        result = estimate(args.model, args.source, args.slack_plan)
    else:
        result = verify(args.frozen, args.empirical, args.native_file)
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
