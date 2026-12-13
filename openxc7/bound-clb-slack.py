#!/usr/bin/env python3
"""Fit empirical signed slack limits and check independent Basys 3 predictions."""

import argparse
from collections import Counter
import json
from pathlib import Path

from prjxray_corrections import PART, digest


CHECKS = ("setup", "hold")


def load(path):
    return json.loads(path.read_text())


def measurements(plans, check, directory):
    source = directory / "slack-verification.json"
    native = load(source)
    plan = plans[check]
    observed = native["results"]
    stress_path = directory / "slack-plan.json"
    stress = load(stress_path)["predictions"]
    if (native["check"] != check or native["predictions_sha256"] != digest(stress_path)
            or observed.keys() != plan["rows"].keys() or observed.keys() != stress.keys()):
        raise ValueError(f"Native and predicted {check} paths do not match")
    for case, row in stress.items():
        if (row["requirement_ps"] != plan["requirement_ps"]
                or row["uncertainty_ps"] != plan["assumed_total_uncertainty_ps"]
                or row["calibrated_data"] != plan["rows"][case]["existing_fitted_slack_ps"]):
            raise ValueError(f"Timing inputs disagree for {check} {case}")
    return source, {case: row["reference_slack_ps"] for case, row in observed.items()}


def fit(inputs):
    by_check = {check: {} for check in CHECKS}
    sources = {}
    for seed, model_name, prediction_name, *runs in inputs:
        model, prediction = Path(model_name), Path(prediction_name)
        plan = load(prediction)
        training = load(model)["training"]
        model_sha256 = digest(model)
        if seed in training or seed in sources or plan["model_sha256"] != model_sha256 or plan["part"] != PART:
            raise ValueError(f"Seed {seed} must supply independent predictions for the sample model")
        proof = {"predictions_sha256": digest(prediction), "model_sha256": model_sha256}
        for check, run in zip(CHECKS, map(Path, runs), strict=True):
            source, native = measurements(plan["checks"], check, run)
            proof[f"{check}_benchmark_sha256"] = digest(source)
            errors = [plan["checks"][check]["rows"][case]["residual_adjusted_slack_ps"] - actual
                      for case, actual in native.items()]
            by_check[check][seed] = {
                "paths": len(errors), "worst_overestimate_ps": max(0, max(errors)),
                "worst_underestimate_ps": max(0, -min(errors)),
            }
        sources[seed] = proof
    offsets = {}
    for check, builds in by_check.items():
        offsets[check] = {"per_build": builds, "number_of_prior_errors": sum(row["paths"] for row in builds.values()),
                          "conservative_slack_offset_ps": max(row["worst_overestimate_ps"] for row in builds.values()),
                          "optimistic_slack_offset_ps": max(row["worst_underestimate_ps"] for row in builds.values())}
    return {"part": PART, "controls": offsets, "sources": sources,
            "scope": "Empirical signed limits for Basys 3 fixed-route CLB slack"}


def predict(bounds_file, prediction_file):
    bounds, prediction = load(bounds_file), load(prediction_file)
    if bounds["part"] != PART or prediction["part"] != PART:
        raise ValueError("Expected Basys 3 bounds and slack predictions")
    checks = {}
    for check in CHECKS:
        limits = bounds["controls"][check]
        lower_offset = limits["conservative_slack_offset_ps"]
        upper_offset = limits["optimistic_slack_offset_ps"]
        rows = {}
        for case, row in prediction["checks"][check]["rows"].items():
            slack = row["residual_adjusted_slack_ps"]
            lower, upper = slack - lower_offset, slack + upper_offset
            decision = "pass" if lower >= 0 else "fail" if upper < 0 else "reference-check"
            rows[case] = {"interval_ps": [lower, upper], "classification": decision}
        checks[check] = {"offsets_ps": [lower_offset, upper_offset], "paths": rows}
    return {"part": PART, "bounds_sha256": digest(bounds_file), "checks": checks,
            "residual_predictions_sha256": digest(prediction_file)}


def verify(bounds, residual, predictions, runs):
    saved = load(predictions)
    if saved != predict(bounds, residual):
        raise ValueError("The saved slack range calculations changed")
    results = {}
    for check, run in zip(CHECKS, runs, strict=True):
        path, actual = measurements(load(residual)["checks"], check, run)
        rows = saved["checks"][check]["paths"]
        by_class = Counter({"pass": 0, "fail": 0, "reference-check": 0})
        by_class.update(row["classification"] for row in rows.values())
        results[check] = {
            "classifications": by_class, "paths": len(rows), "native_benchmark_sha256": digest(path),
            "reference_failures": sum(value < 0 for value in actual.values()),
            "false_passes": [case for case, row in rows.items() if row["classification"] == "pass" and actual[case] < 0],
            "false_failures": [case for case, row in rows.items() if row["classification"] == "fail" and actual[case] >= 0],
            "outside_empirical_bounds": [case for case, row in rows.items()
                                         if not row["interval_ps"][0] <= actual[case] <= row["interval_ps"][1]],
        }
    return {"part": PART, "predictions_sha256": digest(predictions), "measurements": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    training = commands.add_parser("fit")
    training.add_argument("--sample", nargs=5, action="append", required=True,
                          metavar=("SEED", "MODEL", "PREDICTIONS", "SETUP", "HOLD"))
    for name in ("predict", "verify"):
        action = commands.add_parser(name)
        action.add_argument("bounds", type=Path)
        action.add_argument("residual", type=Path)
        if name == "verify":
            action.add_argument("predictions", type=Path)
            action.add_argument("setup", type=Path)
            action.add_argument("hold", type=Path)
        action.add_argument("--output", type=Path, required=True)
    training.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.mode == "fit":
        result = fit(args.sample)
    elif args.mode == "predict":
        result = predict(args.bounds, args.residual)
    else:
        result = verify(args.bounds, args.residual, args.predictions, (args.setup, args.hold))
    with args.output.open("x") as stream:
        stream.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(args.output)


if __name__ == "__main__":
    main()
