#!/usr/bin/env python3
"""Fit and test a residual correction for fixed-route Basys 3 CLB slack."""

import argparse
from collections import Counter
import json
from math import ceil
from pathlib import Path
import re
import runpy
from statistics import median

import numpy as np

from fixed_route_timing import sdf_delays
from prjxray_corrections import PART, digest


DIRECTORY = Path(__file__).resolve().parent
CALIBRATION = runpy.run_path(str(DIRECTORY / "calibrate-clb-timing.py"))
SLACK = runpy.run_path(str(DIRECTORY / "compare-clb-slack.py"))
FEATURES = (
    "open_routing", "single", "double", "quad", "hex", "long", "local", "pips", "fanout", "x_distance", "y_distance",
    "launch_slice_m", "capture_slice_m", "same_clock_row", *(f"launch_{slot}" for slot in "ABC"),
    *(f"capture_{slot}" for slot in "ABC"), *(f"lut_pin_{i}" for i in range(5)),
)
PHYSICAL_PIN_FEATURES = (
    *(feature for feature in FEATURES if not feature.startswith("lut_pin_")),
    *(f"physical_lut_pin_{i}" for i in range(1, 7)),
)
ROUTE_LENGTH = re.compile(r"^[NSWE]{2}([0-9]+)")
LENGTH_GROUP = {1: "single", 2: "double", 4: "quad", 6: "hex"}
CHECKS = ("setup", "hold")
ARTIFACTS = ("open.sdf", "paths-request.tsv", "repeated-routed.json")
RIDGE_PENALTY = 12


def load(path):
    return json.loads(path.read_text())


def save(path, value):
    with path.open("x") as output:
        output.write(json.dumps(value, indent=2, sort_keys=True) + "\n")


def route_counts(lut, pin, ff, routing):
    site, bel = lut["attributes"]["NEXTPNR_BEL"].split("/")
    physical_pin = int(lut["attributes"][f"X_ORIG_PORT_{pin}"][1:]) + 1
    ff_site, ff_bel = ff["attributes"]["NEXTPNR_BEL"].split("/")
    start, sink = f"SITEWIRE/{ff_site}/{ff_bel[0]}Q", f"SITEWIRE/{site}/{bel[0]}{physical_pin}"
    parent = {}
    tokens = iter(routing.split(";"))
    for node, edge, _ in zip(tokens, tokens, tokens, strict=True):
        if edge and not edge.startswith("SITEPIP/"):
            source, _, destination = edge.partition("->")
            if destination != node:
                raise ValueError(f"Route edge {edge} does not feed {node}")
            parent[node] = source
    path = [sink]
    while path[-1] != start:
        predecessor = parent.get(path[-1])
        if predecessor is None or predecessor in path:
            raise ValueError(f"Cannot trace the data route from {start} to {sink}")
        path.append(predecessor)
    counts = Counter()
    for wire in path:
        local = wire.rsplit("/", 1)[-1]
        if local.startswith("IMUX"):
            continue
        if (length := ROUTE_LENGTH.match(local)):
            counts[LENGTH_GROUP.get(int(length[1]), "long")] += 1
        elif wire.startswith(("INT_L_", "INT_R_")):
            counts["local"] += 1
    return {"pips": len(path)-1, f"physical_lut_pin_{physical_pin}": 1, **counts}


def open_cases(directory, calibration_only=False, feature_names=FEATURES):
    graph, = load(directory / "repeated-routed.json")["modules"].values()
    cells = graph["cells"]
    routes = {net["bits"][0]: net["attributes"]["ROUTING"] for net in graph["netnames"].values()
              if len(net["bits"]) == 1 and net["attributes"].get("ROUTING")}
    fanout = Counter(bit for cell in cells.values() for pin, bits in cell["connections"].items()
                     if cell["port_directions"][pin] == "input" for bit in bits)
    delays = sdf_delays(directory / "open.sdf")
    legs = SLACK["clock_legs"](delays)
    for case in CALIBRATION["records"](directory / "paths-request.tsv"):
        if calibration_only and case["cohort"] != "calibration":
            continue
        lut, launch = (cells[case[key]] for key in ("lut", "launch"))
        pin = case["lut_pin"]
        bit, = lut["connections"][pin]
        features = route_counts(lut, pin, launch, routes[bit])
        first, _, from_bel, from_kind = CALIBRATION["capture_slice"](case["vivado_launch"])
        last, _, to_bel, to_kind = CALIBRATION["capture_slice"](case["vivado_capture"])
        x0, y0 = map(int, first.split("_X")[1].split("Y"))
        x1, y1 = map(int, last.split("_X")[1].split("Y"))
        opened = CALIBRATION["open_path"](delays, case)
        launch_clock, launch_leg = legs[f"{case['launch']}/CK"]
        capture_clock, capture_leg = legs[f"{case['capture']}/CK"]
        if launch_clock != capture_clock:
            raise ValueError(f"Different open clocks on {case['case']}")
        features.update(open_routing=opened["net"] + opened["local"], fanout=fanout[bit],
                        x_distance=abs(x1-x0), y_distance=abs(y1-y0), same_clock_row=y0//50 == y1//50,
                        launch_slice_m=from_kind == "SLICEM", capture_slice_m=to_kind == "SLICEM")
        features.update({f"launch_{from_bel}": 1, f"capture_{to_bel}": 1, f"lut_pin_{pin[1:]}": 1})
        yield case, [features.get(name, 0) for name in feature_names], opened, capture_leg - launch_leg


def fit(calibration_file, training, calibration_only, feature_names=FEATURES):
    model = load(calibration_file)["model"]
    points = {check: [] for check in CHECKS}
    input_hashes = {}
    for seed, dirname in training:
        directory = Path(dirname)
        if seed in input_hashes:
            raise ValueError(f"Duplicate training build {seed}")
        cases = list(open_cases(directory, seed in calibration_only, feature_names))
        input_hashes[seed] = {"sha256": {name: digest(directory / name) for name in (*ARTIFACTS, "paths.tsv")},
                              "calibration_cohort_only": seed in calibration_only, "native_reports_sha256": {}}
        for check in CHECKS:
            table = SLACK["path_table"](directory, check)
            cells = SLACK["sdf_input_checks"](directory / "open.sdf", check)
            reports = {}
            for case, features, opened, skew in cases:
                name = case["case"]
                native, reports[name] = SLACK["native_path"](directory, case, table[name], check)
                cell, = cells[case["capture"]]
                data = CALIBRATION["model_delay"](case, opened, model[check])
                expected = SLACK["slack"](check, native["requirement"], data, skew, cell, native["uncertainty"])
                points[check].append((features, native["slack"] - expected))
            input_hashes[seed]["native_reports_sha256"][check] = reports

    result = {}
    for check, rows in points.items():
        features, residuals = zip(*rows)
        sample = np.asarray(features, dtype=float)
        mean = sample.mean(axis=0)
        scale = sample.std(axis=0)
        scale[scale == 0] = 1
        design = np.column_stack((np.ones(len(sample)), (sample-mean)/scale))
        penalty = np.diag([0] + [RIDGE_PENALTY] * len(feature_names))
        weights = np.linalg.solve(design.T @ design + penalty, design.T @ np.asarray(residuals))
        result[check] = {"mean": mean.tolist(), "scale": scale.tolist(), "weights": weights.tolist(),
                         "training_examples": len(rows)}
    return {"part": PART, "method": "ridge residual above calibrated CLB slack", "ridge_penalty": RIDGE_PENALTY,
            "features": feature_names, "calibration_sha256": digest(calibration_file), "training": input_hashes,
            "coefficients": result}


def predict(directory, model_file, setup_period, setup_uncertainty, hold_uncertainty):
    model = load(model_file)
    feature_names = tuple(model["features"])
    if feature_names not in (FEATURES, PHYSICAL_PIN_FEATURES) or model["part"] != PART:
        raise ValueError("Unexpected CLB residual model")
    base = load(directory / "predictions.json")["predictions"]
    cases = list(open_cases(directory, feature_names=feature_names))
    checks = {}
    for check, requirement, uncertainty in (("setup", setup_period, setup_uncertainty), ("hold", 0, hold_uncertainty)):
        cells = SLACK["sdf_input_checks"](directory / "open.sdf", check)
        weights, mean, scale = (np.asarray(model["coefficients"][check][key]) for key in ("weights", "mean", "scale"))
        rows = {}
        for case, features, _, skew in cases:
            name = case["case"]
            cell, = cells[case["capture"]]
            fitted = SLACK["slack"](check, requirement, base[name]["fitted_ps"][check], skew, cell, uncertainty)
            correction = round(weights[0] + ((np.asarray(features)-mean)/scale) @ weights[1:])
            rows[name] = {"existing_fitted_slack_ps": fitted, "residual_adjusted_slack_ps": fitted + correction,
                          "learned_delta_ps": correction}
        checks[check] = {"requirement_ps": requirement, "assumed_total_uncertainty_ps": uncertainty, "rows": rows}
    return {"part": PART, "model_sha256": digest(model_file), "checks": checks,
            "predicted_artifacts_sha256": {name: digest(directory / name) for name in (*ARTIFACTS, "predictions.json")}}


def verify(directory, predictions, runs):
    plan = load(predictions)
    if any(digest(directory / name) != value for name, value in plan["predicted_artifacts_sha256"].items()):
        raise ValueError("Timing inputs changed after prediction")
    measured = {}
    for check, run in zip(CHECKS, runs, strict=True):
        expected = plan["checks"][check]
        stress = load(run / "slack-plan.json")["predictions"]
        native = run / "slack-verification.json"
        results = load(native)["results"]
        if stress.keys() != expected["rows"].keys() or stress.keys() != results.keys():
            raise ValueError(f"Timing path sets disagree for {check}")
        for name, data in expected["rows"].items():
            row = stress[name]
            if (row["calibrated_data"], row["requirement_ps"], row["uncertainty_ps"]) != (
                    data["existing_fitted_slack_ps"], expected["requirement_ps"], expected["assumed_total_uncertainty_ps"]):
                raise ValueError(f"Saved prediction differs from the {check} baseline for {name}")
        observed = {name: row["reference_slack_ps"] for name, row in results.items()}
        actual_failures = {name for name, value in observed.items() if value < 0}
        metrics = {}
        for method in ("existing_fitted_slack_ps", "residual_adjusted_slack_ps"):
            values = {name: row[method] for name, row in expected["rows"].items()}
            predicted_failures = {name for name, value in values.items() if value < 0}
            errors = sorted(abs(value - observed[name]) for name, value in values.items())
            metrics[method] = {"median_ps": median(errors), "p95_ps": errors[ceil(.95*len(errors))-1], "max_ps": errors[-1],
                               "false_passes": len(actual_failures-predicted_failures),
                               "false_failures": len(predicted_failures-actual_failures)}
        measured[check] = {"paths": len(observed), "reference_failures": len(actual_failures), "metrics": metrics,
                           "native_benchmark_sha256": digest(native)}
    return {"heldout_predictions_sha256": digest(predictions), "measurements": measured}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    train = commands.add_parser("fit")
    train.add_argument("calibration", type=Path)
    train.add_argument("--training", metavar=("SEED", "REPORTS"), nargs=2, action="append", required=True)
    train.add_argument("--calibration-only", metavar="SEED", action="append", default=[])
    train.add_argument("--physical-lut-pins", action="store_true",
                       help="Fit separate residual terms for all six physical LUT input pins")
    prediction = commands.add_parser("predict")
    prediction.add_argument("cases", type=Path)
    prediction.add_argument("model", type=Path)
    prediction.add_argument("--setup-period", type=int, required=True, help="Setup period in ps")
    prediction.add_argument("--setup-uncertainty", type=int, required=True, help="Total setup uncertainty in ps")
    prediction.add_argument("--hold-uncertainty", type=int, required=True, help="Total hold uncertainty in ps")
    check = commands.add_parser("verify")
    check.add_argument("cases", type=Path)
    check.add_argument("predictions", type=Path)
    check.add_argument("setup", type=Path)
    check.add_argument("hold", type=Path)
    for command in (train, prediction, check):
        command.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "fit":
        features = PHYSICAL_PIN_FEATURES if args.physical_lut_pins else FEATURES
        result = fit(args.calibration, args.training, args.calibration_only, features)
    elif args.command == "predict":
        result = predict(args.cases, args.model, args.setup_period, args.setup_uncertainty, args.hold_uncertainty)
    else:
        result = verify(args.cases, args.predictions, (args.setup, args.hold))
    save(args.output, result)


if __name__ == "__main__":
    main()
