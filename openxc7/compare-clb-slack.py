#!/usr/bin/env python3
"""Compare fixed-route CLB slack estimates against stressed Vivado constraints."""

import argparse
import csv
import json
from math import ceil
from pathlib import Path
import re
from statistics import median

from fixed_route_timing import picoseconds, reference_delays, sdf_delays
from prjxray_corrections import PART, digest


GIVEN_CHECK = re.compile(r"\(SETUPHOLD \((?:posedge|negedge) D\) \(posedge CK\) \(([^()]+)\) \(([^()]+)\)\)")
UNCERTAINTY = re.compile(r"^  Clock Uncertainty:\s+(-?\d+\.\d+)ns", re.MULTILINE)
CHECKS = {"setup": ("Slow", 0), "hold": ("Fast", 1)}


def rows(path):
    with path.open() as source:
        return list(csv.DictReader(source, delimiter="\t"))


def path_table(directory, check):
    selected = [row for row in rows(directory / "paths.tsv") if row["check"] == check]
    table = {row["case"]: row for row in selected}
    if len(table) != len(selected):
        raise ValueError(f"Duplicate {check} paths in {directory}")
    return table


def sdf_input_checks(path, check):
    _, field = CHECKS[check]
    active = False
    instance = ""
    constraints = {}
    with path.open() as sdf:
        for line in map(str.strip, sdf):
            if line.startswith("(CELLTYPE "):
                active = line == '(CELLTYPE "SLICE_FFX")'
            elif active and (match := re.fullmatch(r"\(INSTANCE ([^()]+)\)", line)):
                instance = match[1]
            elif active and (match := GIVEN_CHECK.fullmatch(line)):
                constraints.setdefault(instance, set()).update(map(int, match.groups()[field].split(":")))
    return constraints


def clock_legs(delays):
    legs = {}
    for (instance, source, sink), edges in delays.items():
        if instance or not re.fullmatch(r"ff_\d+/CK", sink):
            continue
        samples = {value for edge in edges for value in edge}
        if len(samples) != 1 or sink in legs:
            raise ValueError(f"Expected one scalar open clock leg for {sink}")
        legs[sink] = (source, samples.pop())
    return legs


def native_path(directory, case, row, check):
    corner, _ = CHECKS[check]
    expected = f"{case['vivado_launch']}/C", f"{case['vivado_capture']}/D", corner
    if (row["startpoint"], row["endpoint"], row["corner"]) != expected:
        raise ValueError(f"Vivado changed the {check} endpoints or corner for {case['case']}")
    report = directory / "reports" / f"{case['case']}-{check}.rpt"
    content = report.read_text()
    timing = reference_delays(content, case["vivado_lut_pin"], check)
    if f"{case['vivado_lut']}/O" not in content or timing["data"] != picoseconds(row["datapath_ns"]):
        raise ValueError(f"The {check} report disagrees with the path table for {case['case']}")
    uncertainty = UNCERTAINTY.search(content)
    timing["uncertainty"] = picoseconds(uncertainty[1]) if uncertainty else 0
    timing["requirement"] = picoseconds(row["requirement_ns"])
    timing["slack"] = picoseconds(row["slack_ns"])
    capture = timing["capture_constraint"]
    expected_slack = slack(check, timing["requirement"], timing["data"], timing["clock_path_skew"],
                           -capture if check == "setup" else capture, timing["uncertainty"])
    if abs(expected_slack - timing["slack"]) > 2:
        raise ValueError(f"The {check} report components disagree with slack for {case['case']}")
    return timing, digest(report)


def slack(check, requirement, data, skew, cell_check, uncertainty):
    margin = requirement + skew - data if check == "setup" else data - skew
    return margin - cell_check - uncertainty


def checkpoint(directory):
    found = re.findall(r"^Command: open_checkpoint (.+)$", (directory / "native.log").read_text(), re.MULTILINE)
    if len(found) != 1:
        raise ValueError(f"Expected one routed checkpoint in {directory}")
    return (directory / found[0]).resolve(strict=True)


def physical_routing_data(baseline, plan, request, check, cell_model, routing_plan):
    model = json.loads(cell_model.read_text())
    route = json.loads(routing_plan.read_text())
    if (model["part"] != PART or route["part"] != PART or digest(cell_model) != plan["calibration_sha256"]
            or route["request_sha256"] != plan["request_sha256"]
            or route["routed_sha256"] != digest(baseline / "physical-routed.json")
            or route["sdf_sha256"] != digest(baseline / "physical.sdf")
            or route["paths"].keys() != {case["case"] for case in request}):
        raise ValueError("The physical routing estimates do not match the fixed-route timing inputs")
    propagation = model["model"][check]
    methods = {"physical_routing": "calibrated_ps"}
    if "region_aware" in route:
        methods["region_aware_routing"] = "region_aware_ps"
    delays = {method: {} for method in methods}
    for case in request:
        name = case["case"]
        slot = case["vivado_launch"].split("_")[-2]
        cell_delay = propagation["clock_to_q_by_bel"][slot] + propagation["lut_delay_by_input"][case["lut_pin"]]
        for method, field in methods.items():
            delays[method][name] = round(cell_delay + route["paths"][name][check][field])
    return delays


def predict(baseline, check, value, physical_routing=None):
    artifacts = {name: digest(baseline / name) for name in ("paths-request.tsv", "paths.tsv", "connections.tsv",
                 "route-status.rpt", "open.sdf", "predictions.json", "transfer-verification.json")}
    transfer = json.loads((baseline / "transfer-verification.json").read_text())
    transfer_plan = json.loads((baseline / "predictions.json").read_text())
    expected_hashes = {"sampling_sha256": "paths-request.tsv", "paths_sha256": "paths.tsv",
                       "connections_sha256": "connections.tsv", "predictions_sha256": "predictions.json"}
    if (any(transfer[key] != artifacts[filename] for key, filename in expected_hashes.items())
            or transfer_plan["open_sdf_sha256"] != artifacts["open.sdf"]):
        raise ValueError("The reference timing transfer inputs do not match its verified record")
    request = rows(baseline / "paths-request.tsv")
    table = path_table(baseline, check)
    data = {row["case"]: row for row in transfer["paths"] if row["check"] == check}
    if not request or len(request) != len(table) or table.keys() != data.keys() or table.keys() != {
            row["case"] for row in request}:
        raise ValueError("Expected timing results for the same paths in the reference and transfer")
    sdf = baseline / "open.sdf"
    legs = clock_legs(sdf_delays(sdf))
    checks = sdf_input_checks(sdf, check)
    physical_data = physical_routing_data(baseline, transfer_plan, request, check, *physical_routing) if physical_routing else {}
    predictions = {}
    reference_reports = {}
    for case in request:
        name = case["case"]
        launch_clock, launch_delay = legs[f"{case['launch']}/CK"]
        capture_clock, capture_delay = legs[f"{case['capture']}/CK"]
        if launch_clock != capture_clock or len(checks[case["capture"]]) != 1:
            raise ValueError(f"Expected a common clock and scalar open {check} check for {name}")
        cell_check, = checks[case["capture"]]
        native, reference_reports[name] = native_path(baseline, case, table[name], check)
        if check == "setup" and not 0 < value < native["requirement"]:
            raise ValueError("The requested setup period must tighten the reference period")
        requirement = value if check == "setup" else native["requirement"]
        uncertainty = native["uncertainty"] + (value if check == "hold" else 0)
        skew = capture_delay - launch_delay
        predictions[name] = {"requirement_ps": requirement, "uncertainty_ps": uncertainty,
                             "open_clock_skew_ps": skew, "open_cell_check_ps": cell_check,
                             **{method: slack(check, requirement, data[name][field], skew, cell_check, uncertainty)
                                for method, field in (("raw", "baseline_ps"), ("calibrated_data", "fit_ps"))}}
        for method, delays in physical_data.items():
            predictions[name][method] = slack(check, requirement, delays[name], skew, cell_check, uncertainty)
    result = {"check": check, "constraint_ps": value, "reference_artifacts_sha256": artifacts,
              "reference_reports_sha256": reference_reports, "checkpoint_sha256": digest(checkpoint(baseline)),
              "predictions": predictions}
    if physical_routing:
        cell_model, route_plan = physical_routing
        result["cell_model_sha256"] = digest(cell_model)
        result["physical_routing_predictions_sha256"] = digest(route_plan)
    return result


def verify(baseline, run, plan):
    inputs = ("paths-request.tsv", "connections.tsv", "route-status.rpt")
    if any(digest(run / name) != plan["reference_artifacts_sha256"][name] for name in inputs):
        raise ValueError("The constrained timing run changed the selected paths or their routing")
    if digest(checkpoint(run)) != plan["checkpoint_sha256"]:
        raise ValueError("The constrained timing run used a different checkpoint")
    check, estimates = plan["check"], plan["predictions"]
    table = path_table(run, check)
    reference_table = path_table(baseline, check)
    if table.keys() != estimates.keys():
        raise ValueError("The constrained timing run omitted or introduced paths")
    results = {}
    for case in rows(run / "paths-request.tsv"):
        name = case["case"]
        native, report_hash = native_path(run, case, table[name], check)
        estimate = estimates[name]
        if (native["requirement"], native["uncertainty"]) != (estimate["requirement_ps"], estimate["uncertainty_ps"]):
            raise ValueError(f"Vivado applied different {check} constraints on {name}")
        if native["data"] != picoseconds(reference_table[name]["datapath_ns"]):
            raise ValueError(f"Vivado changed the data delay while changing the {check} constraint for {name}")
        results[name] = {"reference_slack_ps": native["slack"], "reference_skew_ps": native["clock_path_skew"],
                         "reference_cell_check_ps": native["capture_constraint"], "report_sha256": report_hash}
    failures = {name for name, result in results.items() if result["reference_slack_ps"] < 0}
    if not failures or len(failures) == len(results):
        raise ValueError(f"The {check} benchmark needs Vivado passing and failing cases")
    metrics = {}
    estimate = next(iter(estimates.values()))
    methods = ["raw", "calibrated_data"]
    methods.extend(method for method in ("physical_routing", "region_aware_routing") if method in estimate)
    for method in methods:
        predicted = {name for name, estimate in estimates.items() if estimate[method] < 0}
        errors = sorted(abs(results[name]["reference_slack_ps"] - estimates[name][method]) for name in results)
        metrics[method] = {"false_passes": len(failures - predicted), "false_failures": len(predicted - failures),
                           "median_abs_ps": median(errors), "p95_abs_ps": errors[ceil(len(errors) * .95) - 1],
                           "max_abs_ps": errors[-1]}
    return {"check": check, "constraint_ps": plan["constraint_ps"], "paths": len(results),
            "reference_failures": len(failures), "metrics": metrics, "predictions_sha256": digest(run / "slack-plan.json"),
            "paths_sha256": digest(run / "paths.tsv"), "results": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("predict", "verify"))
    parser.add_argument("baseline", type=Path, help="verified 10 ns CLB timing transfer directory")
    parser.add_argument("run", type=Path, help="stress run directory with the same paths-request.tsv")
    parser.add_argument("check", choices=CHECKS)
    parser.add_argument("value", type=int, help="setup period or added hold uncertainty, in ps")
    parser.add_argument("--physical-routing", type=Path, nargs=2, metavar=("CELL_MODEL", "ROUTING_PREDICTIONS"),
                        help="also score data delay with the calibrated physical routing model")
    args = parser.parse_args()
    if args.value <= 0:
        parser.error("the constraint must be positive")
    plan = predict(args.baseline, args.check, args.value, args.physical_routing)
    path = args.run / "slack-plan.json"
    if args.phase == "predict":
        with path.open("x") as output:
            output.write(json.dumps(plan, indent=2, sort_keys=True) + "\n")
        return
    if plan != json.loads(path.read_text()):
        raise ValueError("The saved slack predictions differ from the reference timing transfer")
    result = verify(args.baseline, args.run, plan)
    (args.run / "slack-verification.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps({key: value for key, value in result.items() if key != "results"}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
