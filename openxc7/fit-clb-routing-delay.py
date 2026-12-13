#!/usr/bin/env python3
"""Calibrate physical CLB data routing against fixed-route Vivado reports."""

import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import re
import runpy
from statistics import median, quantiles

import numpy as np

from fixed_route_timing import sdf_delays
from prjxray_corrections import PART, digest


ROUTE_COUNTS = runpy.run_path(str(Path(__file__).with_name("fit-clb-slack-residual.py")))["route_counts"]
CORNERS = {"hold": (0, min), "setup": (-1, max)}
FEATURES = ["constant", "physical_corner_delay_ps", "route_pips", "source_net_fanout"]


def load(path):
    return json.loads(path.read_text())


def write(path, value):
    with path.open("x") as stream:
        stream.write(json.dumps(value, indent=2, sort_keys=True) + "\n")


def features(request, routed, sdf):
    design, = load(routed)["modules"].values()
    cells = design["cells"]
    routes = {net["bits"][0]: net["attributes"]["ROUTING"] for net in design["netnames"].values()
              if len(net["bits"]) == 1 and net["attributes"].get("ROUTING")}
    fanout = Counter(bit for cell in cells.values() for pin, bits in cell["connections"].items()
                     if cell["port_directions"][pin] == "input" for bit in bits)
    arcs = sdf_delays(sdf)
    result = {}
    with request.open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            launch, lut, capture, pin = (row[key] for key in ("launch", "lut", "capture", "lut_pin"))
            bit, = cells[lut]["connections"][pin]
            path = ROUTE_COUNTS(cells[lut], pin, cells[launch], routes[bit])
            legs = (("", f"{launch}/Q", f"{lut}/{pin}"), ("", f"{lut}/O6", f"{capture}/D"))
            if row["case"] in result:
                raise ValueError(f"Duplicate path in {request}: {row['case']}")
            result[row["case"]] = {
                check: [1, sum(bound(edge[index] for edge in arcs[key]) for key in legs), path["pips"], fanout[bit]]
                for check, (index, bound) in CORNERS.items()
            }
    return result


def native_data(run, cases):
    proof = run / "transfer-verification.json"
    reference = load(proof)
    for filename, field in (("paths-request.tsv", "sampling_sha256"), ("paths.tsv", "paths_sha256"),
                            ("connections.tsv", "connections_sha256")):
        if digest(run / filename) != reference[field]:
            raise ValueError(f"The fixed-route verification differs from {run / filename}")
    rows = {(row["case"], row["check"]): row["reference_ps"]["routing"] for row in reference["paths"]}
    if len(rows) != len(reference["paths"]) or rows.keys() != {(case, check) for case in cases for check in CORNERS}:
        raise ValueError(f"The measured paths differ from the requested paths in {run}")
    return rows, digest(proof)


def model_fit(samples):
    training = {}
    points = {check: [] for check in CORNERS}
    for seed, run, archive, sdf in samples:
        if seed in training:
            raise ValueError(f"Duplicate training seed {seed}")
        request = run / "paths-request.tsv"
        cases = features(request, archive, sdf)
        native, proof = native_data(run, cases)
        for name, from_open in cases.items():
            for check, row in from_open.items():
                points[check].append((row, native[name, check]))
        training[seed] = {"request_sha256": digest(request), "routed_sha256": digest(archive),
                          "sdf_sha256": digest(sdf), "native_sha256": proof}
    model = {}
    for check, observations in points.items():
        x, y = zip(*observations, strict=True)
        coefficients, _, rank, _ = np.linalg.lstsq(x, y, rcond=None)
        if rank != len(FEATURES):
            raise ValueError(f"The {check} training paths do not constrain every routing parameter")
        model[check] = list(map(float, coefficients))
    return {"part": PART, "training": training, "features": FEATURES, "model": model}


def clock_region_crossings(request):
    with request.open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            sites = (row["vivado_launch"], row["vivado_capture"])
            launch, capture = (int(re.search(r"_X\d+Y(\d+)_", site)[1]) // 50 for site in sites)
            yield row["case"], abs(capture - launch)


def predict(model_path, seed, run, archive, sdf, region_aware=False):
    model = load(model_path)
    if model["part"] != PART or model["features"] != FEATURES or model["model"].keys() != CORNERS.keys():
        raise ValueError(f"Unexpected routing calibration in {model_path}")
    if seed in model["training"]:
        raise ValueError(f"Seed {seed} is present in the calibration training set")
    request = run / "paths-request.tsv"
    cases = features(request, archive, sdf)
    paths = {
        case: {check: {"physical_ps": row[1], "calibrated_ps": float(np.dot(model["model"][check], row))}
               for check, row in from_open.items()}
        for case, from_open in cases.items()
    }
    result = {"part": PART, "seed": seed, "model_sha256": digest(model_path), "request_sha256": digest(request),
              "routed_sha256": digest(archive), "sdf_sha256": digest(sdf), "paths": paths}
    if region_aware:
        for case, crossings in clock_region_crossings(request):
            for estimates in paths[case].values():
                estimates["region_aware_ps"] = estimates["physical_ps"] if crossings else estimates["calibrated_ps"]
        result["region_aware"] = "Use the uncalibrated physical propagation delay across clock rows"
    return result


def metrics(deviations):
    errors = list(map(abs, deviations))
    return {"paths": len(errors), "median_abs_ps": median(errors), "max_abs_ps": max(errors),
            "p95_abs_ps": quantiles(errors, n=20, method="inclusive")[18], "median_signed_ps": median(deviations)}


def verify(plan, run, sealed, by_clock_region=False):
    if load(sealed) != plan:
        raise ValueError(f"The current timing estimates differ from the sealed predictions in {sealed}")
    native, proof = native_data(run, plan["paths"])
    estimators = ("physical", "calibrated", "region_aware") if "region_aware" in plan else ("physical", "calibrated")
    def summarize(cases):
        return {check: {label: metrics([plan["paths"][case][check][f"{label}_ps"] - native[case, check]
                                       for case in cases]) for label in estimators}
                for check in CORNERS}

    result = {**{key: value for key, value in plan.items() if key != "paths"},
              "predictions_sha256": digest(sealed), "native_paths_sha256": proof, "metrics": summarize(plan["paths"])}
    if by_clock_region:
        cohorts = {}
        for case, crossings in clock_region_crossings(run / "paths-request.tsv"):
            group = f"{crossings}_clock_row_boundaries" if crossings else "within_clock_region"
            cohorts.setdefault(group, []).append(case)
        if "within_clock_region" not in cohorts or len(cohorts) < 2:
            raise ValueError("Expected timing paths inside and across clock regions")
        result["clock_region_metrics"] = {group: summarize(cases) for group, cases in cohorts.items()}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    training = actions.add_parser("fit")
    training.add_argument("output", type=Path)
    training.add_argument("--sample", action="append", nargs=4, required=True,
                          metavar=("SEED", "RUN", "ROUTED_JSON", "PHYSICAL_SDF"))
    for action in ("predict", "verify"):
        command = actions.add_parser(action)
        command.add_argument("model", type=Path)
        command.add_argument("seed")
        command.add_argument("--region-aware", action="store_true", help="use physical delay across clock rows")
        for name in ("run", "archive", "sdf"):
            command.add_argument(name, type=Path)
        if action == "verify":
            command.add_argument("predictions", type=Path)
            command.add_argument("--by-clock-region", action="store_true", help="report errors by clock-row crossings")
        command.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.action == "fit":
        samples = [(seed, Path(run), Path(archive), Path(sdf)) for seed, run, archive, sdf in args.sample]
        output = model_fit(samples)
    else:
        plan = predict(args.model, args.seed, args.run, args.archive, args.sdf, args.region_aware)
        output = verify(plan, args.run, args.predictions, args.by_clock_region) if args.action == "verify" else plan
    write(args.output, output)


if __name__ == "__main__":
    main()
