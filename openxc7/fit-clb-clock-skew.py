#!/usr/bin/env python3
"""Fit and verify fixed-route Basys 3 CLB clock skew at both timing corners."""

import argparse
import csv
import json
from math import ceil
from pathlib import Path
import re
from statistics import median

import numpy as np

from prjxray_corrections import PART, digest


CHECKS = ("setup", "hold")
FEATURES = (
    "delta_slice_x", "delta_row_y", "delta_clock_region_y", "delta_distance_to_hclk",
    "delta_square_distance_to_hclk", "crossed_clock_region", "crossed_columns", "crossed_interconnect_side",
    "delta_slicem", "delta_slice_side", "same_hclk_quadrant",
)
SITE = re.compile(r"^(CLBL[LM])_([LR])_X\d+Y\d+_SLICE_X(\d+)Y(\d+)_[A-D]_FDRE$")
CLOCK_FIELDS = tuple(re.compile(pattern) for pattern in (
    r"Clock Path Skew:\s+(-?[\d.]+)ns",
    r"Destination Clock Delay \(DCD\):\s+(-?[\d.]+)ns",
    r"Source Clock Delay\s+\(SCD\):\s+(-?[\d.]+)ns",
    r"Clock Pessimism Removal \(CPR\):\s+(-?[\d.]+)ns",
))


def cases(run):
    with (run / "paths-request.tsv").open() as source:
        return list(csv.DictReader(source, delimiter="\t"))


def geometry(row):
    launch, capture = [SITE.fullmatch(row[key]) for key in ("vivado_launch", "vivado_capture")]
    if launch is None or capture is None:
        raise ValueError(f"Path {row['case']} is outside the supported CLB fixture")
    kind0, side0, x0, y0 = launch.groups()
    kind1, side1, x1, y1 = capture.groups()
    x0, y0, x1, y1 = map(int, (x0, y0, x1, y1))
    region0, region1 = y0 // 50, y1 // 50
    hclk0, hclk1 = y0 % 50 - 24.5, y1 % 50 - 24.5
    return [x1-x0, y1-y0, region1-region0, abs(hclk1)-abs(hclk0), hclk1*hclk1-hclk0*hclk0,
            region0 != region1, x0 != x1, side0 != side1, int(kind1 == "CLBLM")-int(kind0 == "CLBLM"),
            x1 % 2 - x0 % 2, region0 == region1 and (hclk0 < 0) == (hclk1 < 0)]


def clock_measurement(path, check):
    text = path.read_text()
    values = [pattern.search(text) for pattern in CLOCK_FIELDS]
    if not all(values):
        raise ValueError(f"Missing native clock fields in {path}")
    skew, destination, source, pessimism = [round(float(match[1]) * 1000) for match in values]
    signed = pessimism if check == "setup" else -pessimism
    if abs(destination - source + signed - skew) > 2:
        raise ValueError(f"Native clock path components disagree in {path}")
    return {"actual_skew_ps": skew, "destination_clock_ps": destination, "source_clock_ps": source,
            "pessimism_removal_ps": signed}


def read_training(inputs, calibration_only):
    samples = {check: [] for check in CHECKS}
    sources = {}
    for seed, path in inputs:
        if seed in sources:
            raise ValueError(f"Duplicate training build {seed}")
        run = Path(path)
        selected = [row for row in cases(run) if seed not in calibration_only or row["cohort"] == "calibration"]
        if not selected:
            raise ValueError(f"No eligible training cases from build {seed}")
        reports = {}
        for check in CHECKS:
            for row in selected:
                name = f"{row['case']}-{check}.rpt"
                report = run / "reports" / name
                samples[check].append((geometry(row), clock_measurement(report, check)["actual_skew_ps"]))
                reports[name] = digest(report)
        sources[seed] = {"calibration_only": seed in calibration_only, "paths_sha256": digest(run / "paths-request.tsv"),
                         "reports_sha256": reports}
    return samples, sources


def fit(samples):
    geometry_values = np.asarray([row[0] for row in samples], dtype=float)
    target = np.asarray([row[1] for row in samples], dtype=float)
    center = geometry_values.mean(axis=0)
    scale = geometry_values.std(axis=0)
    scale[scale == 0] = 1
    design = np.column_stack((np.ones(len(samples)), (geometry_values - center) / scale))
    penalty = np.diag([0] + [12] * len(FEATURES))
    coefficients = np.linalg.solve(design.T @ design + penalty, design.T @ target)
    return {"center": center.tolist(), "scale": scale.tolist(), "coefficients": coefficients.tolist(),
            "mean_observation": float(target.mean()), "examples": len(samples)}


def predict(run, model_path):
    model = json.loads(model_path.read_text())
    if model["part"] != PART or tuple(model["features"]) != FEATURES:
        raise ValueError("Unexpected clock skew model")
    rows = cases(run)
    checks = {}
    for check in CHECKS:
        fitted = model["checks"][check]
        weight = np.asarray(fitted["coefficients"])
        values = {}
        for row in rows:
            vector = (np.asarray(geometry(row)) - fitted["center"]) / fitted["scale"]
            values[row["case"]] = round(weight[0] + vector @ weight[1:])
        checks[check] = {"geometry_ps": values, "mean_ps": round(fitted["mean_observation"])}
    return {"part": PART, "checks": checks, "model_sha256": digest(model_path),
            "requested_paths_sha256": digest(run / "paths-request.tsv")}


def score(observed, predictions):
    errors = sorted(abs(a - b) for a, b in zip(observed, predictions, strict=True))
    return {"median_absolute_ps": median(errors), "p95_absolute_ps": errors[ceil(.95*len(errors))-1],
            "max_absolute_ps": errors[-1], "paths": len(errors)}


def verify(run, model, saved):
    plan = json.loads(saved.read_text())
    if plan != predict(run, model):
        raise ValueError("The saved clock assignment differs from the fixed paths or model")
    result = {}
    for check, prediction in plan["checks"].items():
        measurements, reports = {}, {}
        for case, skew in prediction["geometry_ps"].items():
            path = run / "reports" / f"{case}-{check}.rpt"
            measurements[case] = {**clock_measurement(path, check), "geometry_ps": skew}
            reports[case] = digest(path)
        observed = [row["actual_skew_ps"] for row in measurements.values()]
        result[check] = {
            "cases": measurements, "native_reports_sha256": reports,
            "metrics": {
                "equal_clock_legs": score(observed, [0] * len(observed)),
                "constant_prior_mean": score(observed, [prediction["mean_ps"]] * len(observed)),
                "geometry": score(observed, list(prediction["geometry_ps"].values())),
            },
        }
    return {"part": PART, "predictions_sha256": digest(saved), "measurements": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    train = commands.add_parser("fit")
    train.add_argument("--training", nargs=2, action="append", required=True, metavar=("SEED", "RUN"))
    train.add_argument("--calibration-only", action="append", default=[], metavar="SEED")
    for name in ("predict", "verify"):
        phase = commands.add_parser(name)
        phase.add_argument("run", type=Path)
        phase.add_argument("model", type=Path)
        if name == "verify":
            phase.add_argument("predictions", type=Path)
        phase.add_argument("--output", type=Path, required=True)
    train.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.mode == "fit":
        samples, sources = read_training(args.training, set(args.calibration_only))
        result = {"part": PART, "features": FEATURES, "training": sources,
                  "checks": {check: fit(values) for check, values in samples.items()}}
    elif args.mode == "predict":
        result = predict(args.run, args.model)
    else:
        result = verify(args.run, args.model, args.predictions)
    with args.output.open("x") as target:
        target.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(args.output)


if __name__ == "__main__":
    main()
