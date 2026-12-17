#!/usr/bin/env python3
"""Fit and check data-path timing on the Basys 3 routed right-side CLB bank."""

import argparse
from collections import defaultdict
import csv
from hashlib import sha256
from itertools import islice
import json
from math import ceil
from pathlib import Path
import re
from statistics import linear_regression, median

from fixed_route_timing import picoseconds, reference_delays, sdf_delays
from prjxray_corrections import PART, digest
import xc7target


CHECKS = {"setup": ("Slow", "10.000"), "hold": ("Fast", "0.000")}
COHORTS = ("calibration", "heldout")
HOLDOUT_COLUMNS = {18, 19, 48, 49}
CLB_TYPES = {"CLBLL_L", "CLBLL_R", "CLBLM_L", "CLBLM_R"}
MIXED_CONNECTIONS = ("cross_column", "within_column")
PINS = {f"A{i}": f"I{i - 1}" for i in range(1, 7)}
REQUEST = ("case", "launch", "lut", "capture", "lut_pin", "vivado_launch", "vivado_lut", "vivado_lut_pin",
           "vivado_capture", "cohort", "separation_group", "separation")
REGISTER = re.compile(r"(CLBL[LM]_[LR]_X\d+Y\d+)_SLICE_X(\d+)Y\d+_([ABCD])_FDRE")
PIP = re.compile(r"([^/]+)/[^.]+\.(.+?)(<<->>|<->|->>|->)(.+)")
MATCHED = {"fixed_route_vivado_replay_matched", "documented_no_direct_bits_always", "documented_no_direct_bits_default"}


def records(path):
    with path.open() as source:
        return list(csv.DictReader(source, delimiter="\t"))


def routed_cells(build):
    module, = json.loads((build / "routed.json").read_text())["modules"].values()
    return module["cells"]


def replay_name(cells, name, site_tiles, verilog):
    site, bel = cells[name]["attributes"]["NEXTPNR_BEL"].split("/")
    native = f"{site_tiles[site]}_{site}_{bel[0]}"
    native += "_FDRE" if bel.endswith("FF") else "LUT"
    if f") {native} (" not in verilog:
        raise ValueError(f"The replay is missing the placed primitive {native}")
    return site, native if bel.endswith("FF") else f"{native}/LUT6"


def prepare(build, replay, run, database, use_model, mixed, clock_regions):
    from prjxray.db import Database
    grid = Database(str(database), PART).grid()
    sites = {site: tile for tile in grid.tiles() if tile.startswith(("CLBLL_", "CLBLM_"))
             for site in grid.gridinfo_at_tilename(tile).sites}
    cells = routed_cells(build)
    placed = (name for name in cells if name.startswith(("ff_", "lut_")) and name.split("_")[-1].isdigit())
    verilog = (replay / "replay.v").read_text()
    bindings = {name: replay_name(cells, name, sites, verilog) for name in placed}
    sources = {cells[name]["connections"]["Q"][0]: name for name in bindings if name.startswith("ff_")}
    tile_types = {sites[site].rpartition("_X")[0] for site, _ in bindings.values()}
    if len(bindings) != 2 * len(sources) or (tile_types != CLB_TYPES if mixed else len(tile_types) != 1):
        raise ValueError("The placed LUT and register pairs differ from the requested CLB tile scope")
    if not use_model and (tile_types != {"CLBLL_R"} or len(sources) != 600):
        raise ValueError("Expected the fully distributed 600-pair CLBLL_R calibration fixture")
    strata = defaultdict(list)
    for lut in (name for name in bindings if name.startswith("lut_")):
        capture = "ff_" + lut[4:]
        sink_site, native_capture = bindings[capture]
        _, native_lut = bindings[lut]
        column, row = map(int, sink_site.split("X", 1)[1].split("Y", 1))
        if use_model:
            cohort = "transfer"
        else:
            cohort = "heldout" if column in HOLDOUT_COLUMNS else "calibration"
        connections = cells[lut]["connections"]
        if connections["O6"] != cells[capture]["connections"]["D"]:
            raise ValueError(f"The placed LUT {lut} has a different register sink")
        for port, bits in connections.items():
            if port not in PINS or len(bits) != 1 or bits[0] not in sources:
                continue
            launch = sources[bits[0]]
            launch_site, native_launch = bindings[launch]
            separation = abs(row - int(launch_site.split("Y", 1)[1]))
            group = "near" if separation <= 5 else "medium" if separation <= 14 else "far"
            tile_type = sites[sink_site].rpartition("_X")[0] if mixed else ""
            if mixed:
                cohort = mixed_connection(native_launch, native_capture, clock_regions)
                if cohort == "cross_clock_region":
                    boundaries = abs(clock_row(sites[sink_site]) - clock_row(sites[launch_site]))
                    group = f"{boundaries}_clock_row_boundaries"
            if clock_regions and cohort != "cross_clock_region" and group != "far":
                continue
            values = (launch, lut, capture, port, native_launch, native_lut, PINS[port], native_capture,
                      cohort, group, separation)
            key = sha256("\t".join(map(str, values)).encode()).hexdigest()
            strata[cohort, tile_type, group, port].append((key, values))
    run.mkdir()
    with (run / "paths-request.tsv").open("w") as output:
        writer = csv.writer(output, delimiter="\t", lineterminator="\n")
        writer.writerow(REQUEST)
        ordered = []
        for (cohort, _, _, _), samples in sorted(strata.items()):
            sample_limit = 1 if mixed else 3
            if cohort == "cross_clock_region":
                sample_limit = 6
            ordered.extend(values for _, values in islice(sorted(samples), sample_limit))
        writer.writerows((f"path_{index:03d}", *values) for index, values in enumerate(ordered))


def check_replay(build, replay, run):
    manifest = replay / "replay-verification.json"
    audit = json.loads(manifest.read_text())
    if audit["unresolved_open_only_positions"] or audit["unresolved_replay_only_positions"]:
        raise ValueError("The routed timing replay has unexplained configuration changes")
    for key, path in {"vivado_route_status_sha256": run / "route-status.rpt",
                      "open_bitstream_sha256": build / "design.bit",
                      "vivado_replay_bitstream_sha256": replay / "replay.bit",
                      "replay_feature_evidence_sha256": replay / "replay-feature-evidence.tsv"}.items():
        if audit[key] != digest(path):
            raise ValueError(f"The timing run and replay evidence differ for {path}")
    repeated = {"routed.json": "repeated-routed.json", "design.fasm": "repeated.fasm", "timing.json": "repeated-timing.json"}
    for original, regenerated in repeated.items():
        if digest(build / original) != digest(run / regenerated):
            raise ValueError(f"The nextpnr timing export changed {original}")
    checkpoints = re.findall(r"^Command: open_checkpoint (.+)$", (run / "native.log").read_text(), re.MULTILINE)
    if len(checkpoints) != 1 or (run / checkpoints[0]).resolve() != (replay / "replay.dcp").resolve():
        raise ValueError("The timing reference used a different routed checkpoint")
    return manifest


def check_switches(replay, run, cases):
    statuses = {r["feature"]: r["replay_status"] for r in records(replay / "replay-feature-evidence.tsv")}
    observed = defaultdict(set)
    for row in records(run / "connections.tsv"):
        case, connection, assignment = (row[key] for key in ("case", "connection", "pip"))
        if case not in cases or connection not in ("data", "local"):
            raise ValueError(f"Unexpected connection {case}/{connection}")
        if not assignment and connection == "local":
            tile, side, slot, kind = capture_slice(cases[case]["vivado_capture"])
            feature = f"{tile}.{kind}_X{side}.{slot}FFMUX.O6"
            if statuses.get(feature) != "fixed_route_vivado_replay_matched":
                raise ValueError(f"Local LUT mux {feature} is missing from the replay")
            observed[case, connection].add(feature)
            continue
        match = PIP.fullmatch(assignment)
        if match is None:
            raise ValueError(f"Unrecognized device PIP {assignment}")
        tile, source, direction, sink = match.groups()
        candidates = [f"{tile}.{sink}.{source}"]
        if direction.startswith("<"):
            candidates.append(f"{tile}.{source}.{sink}")
        accepted = {name for name in candidates if statuses.get(name) in MATCHED}
        if not accepted:
            raise ValueError(f"Data PIP {assignment} is missing from the replay")
        observed[case, connection].update(accepted)
    if len(observed) != 2 * len(cases):
        raise ValueError("A timing path is missing its fabric or slice-local switches")


def capture_slice(register):
    tile, column, slot = REGISTER.fullmatch(register).groups()
    side = int(column) % 2
    kind = "SLICEM" if tile.startswith("CLBLM_") and side == 0 else "SLICEL"
    return tile, side, slot, kind


def clock_row(tile):
    return int(tile.rsplit("Y", 1)[1]) // 50


def mixed_connection(launch, capture, clock_regions=False):
    source, _, _, _ = capture_slice(launch)
    destination, _, _, _ = capture_slice(capture)
    if clock_regions and clock_row(source) != clock_row(destination):
        return "cross_clock_region"
    if source.rpartition("_X")[0] != destination.rpartition("_X")[0]:
        return "cross_column"
    if source.rsplit("Y", 1)[0] != destination.rsplit("Y", 1)[0]:
        raise ValueError("Expected this mixed fixture to connect different tile types across columns")
    return "within_column"


def native_path(run, table, name, case, check):
    row = table[name, check]
    corner, period = CHECKS[check]
    if (row["startpoint"], row["endpoint"], row["corner"], row["requirement_ns"]) != (
            f"{case['vivado_launch']}/C", f"{case['vivado_capture']}/D", corner, period):
        raise ValueError(f"Native timing used different constraints or endpoints for {name} {check}")
    report = (run / "reports" / f"{name}-{check}.rpt").read_text()
    delays = reference_delays(report, case["vivado_lut_pin"], check)
    if (f"{case['vivado_lut']}/O" not in report or delays["data"] != picoseconds(row["datapath_ns"])
            or abs(delays["data"] - delays["logic"] - delays["routing"]) > 1
            or abs(delays["logic"] - delays["launch_clock_to_q"] - delays["lut_input_to_output"]) > 1):
        raise ValueError(f"The timing report and path table disagree for {name} {check}")
    delays["slack"] = picoseconds(row["slack_ns"])
    return delays


def open_path(sdf, case):
    launch, lut, capture, pin = (case[key] for key in ("launch", "lut", "capture", "lut_pin"))
    arcs = {"clock_to_q": (launch, "CK", "Q"), "lut": (lut, pin, "O6"),
            "net": ("", f"{launch}/Q", f"{lut}/{pin}"), "local": ("", f"{lut}/O6", f"{capture}/D")}
    result = {}
    for name, arc in arcs.items():
        values = {value for edge in sdf[arc] for value in edge}
        if len(values) != 1:
            raise ValueError(f"Unexpected corner or transition dependence on open arc {arc}")
        result[name], = values
    return result


def fit(check, cases, open_paths, run, table):
    clock, lut, pairs = defaultdict(list), defaultdict(list), []
    for name, case in cases.items():
        if case["cohort"] != "calibration":
            continue
        delays = native_path(run, table, name, case, check)
        clock[case["vivado_launch"].split("_")[-2]].append(delays["launch_clock_to_q"])
        lut[case["lut_pin"]].append(delays["lut_input_to_output"])
        opened = open_paths[name]
        pairs.append((opened["net"] + opened["local"], delays["routing"]))
    fit = linear_regression(*zip(*pairs))
    return {"clock_to_q_by_bel": {key: median(values) for key, values in sorted(clock.items())},
            "lut_delay_by_input": {key: median(values) for key, values in sorted(lut.items())},
            "route_slope": fit.slope, "route_intercept_ps": fit.intercept}


def model_delay(case, opened, model):
    slot = case["vivado_launch"].split("_")[-2]
    return round(model["clock_to_q_by_bel"][slot] + model["lut_delay_by_input"][case["lut_pin"]]
                 + model["route_intercept_ps"] + model["route_slope"] * (opened["net"] + opened["local"]))


def metrics(rows, check, method):
    deviations = [row[f"{method}_error_ps"] for row in rows]
    absolute = sorted(map(abs, deviations))
    return {"paths": len(rows), "median_absolute_error_ps": median(absolute), "max_absolute_error_ps": absolute[-1],
            "p95_absolute_error_ps": absolute[ceil(len(rows) * 0.95) - 1], "median_signed_error_ps": median(deviations),
            "optimistic_setup_or_hold_data_estimates": sum(value < 0 if check == "setup" else value > 0 for value in deviations)}


def compare(run, cases, table, open_paths, plan):
    rows = []
    for name, case in cases.items():
        for check in CHECKS:
            native = native_path(run, table, name, case, check)
            opened = open_paths[name]
            baseline = sum(opened.values())
            adjusted = plan["estimates_ps"][name][check]
            rows.append({"case": name, "check": check, "cohort": case["cohort"], "reference_ps": native,
                         "baseline_open_arcs_ps": opened, "baseline_open_data_ps": baseline, "fitted_open_data_ps": adjusted,
                         "baseline_error_ps": baseline - native["data"], "fitted_error_ps": adjusted - native["data"]})
    statistics = {}
    for check in CHECKS:
        for cohort in COHORTS:
            subset = [row for row in rows if (row["check"], row["cohort"]) == (check, cohort)]
            statistics[f"{cohort}-{check}"] = {method: metrics(subset, check, method) for method in ("baseline", "fitted")}
    return rows, statistics


def transfer(args, cases, opened):
    model_path = args.apply_model
    calibration = json.loads(model_path.read_text())
    if (calibration["part"] != PART or calibration["status"] != "held-out-data-delay-calibration"
            or calibration["tile_type"] != "CLBLL_R" or calibration["clock_period_ns"] != 10):
        raise ValueError("Expected the validated right-side CLB calibration")
    model = calibration["model"]
    predictions = {}
    for name, case in cases.items():
        arcs = opened[name]
        predictions[name] = {"open_arcs_ps": {("clock_q" if key == "clock_to_q" else key): value for key, value in arcs.items()},
                             "baseline_ps": sum(arcs.values()),
                             "fitted_ps": {check: model_delay(case, arcs, fit) for check, fit in model.items()}}
    plan = {"calibration_sha256": digest(model_path), "open_sdf_sha256": digest(args.run / "open.sdf"),
            "request_sha256": digest(args.run / "paths-request.tsv"), "predictions": predictions}
    path = args.run / "predictions.json"
    if args.phase == "predict":
        with path.open("x") as output:
            output.write(json.dumps(plan, indent=2, sort_keys=True) + "\n")
        return
    if json.loads(path.read_text()) != plan:
        raise ValueError("The saved timing transfer predictions differ from the calibrated model")
    compare_transfer(args.run, cases, predictions, plan, args.mixed)


def compare_transfer(run, cases, predictions, plan, mixed):
    measured = records(run / "paths.tsv")
    table = {(row["case"], row["check"]): row for row in measured}
    if len(measured) != 2 * len(cases) or table.keys() != {(name, check) for name in cases for check in CHECKS}:
        raise ValueError("Expected both timing corners for every transfer path")
    rows = []
    for (name, check) in table:
        case = cases[name]
        reference = native_path(run, table, name, case, check)
        tile, _, _, kind = capture_slice(case["vivado_capture"])
        baseline = predictions[name]["baseline_ps"]
        fitted = predictions[name]["fitted_ps"][check]
        rows.append({"case": name, "slice_type": kind, "check": check, "reference_ps": reference,
                     "baseline_ps": baseline, "fit_ps": fitted, "baseline_error_ps": baseline - reference["data"],
                     "fit_error_ps": fitted - reference["data"]})
        if mixed:
            rows[-1].update(connection=case["cohort"], capture_tile_type=tile.rpartition("_X")[0])
    breakdown = {}
    groups = {kind: [row for row in rows if row["slice_type"] == kind]
              for kind in sorted({row["slice_type"] for row in rows})}
    if mixed:
        groups.update((name, [row for row in rows if row["connection"] == name]) for name in sorted({case["cohort"] for case in cases.values()}))
    for cluster, paths in {"all": rows, **groups}.items():
        breakdown[cluster] = {}
        for check in CHECKS:
            subset = [row for row in paths if row["check"] == check]
            breakdown[cluster][check] = {}
            for method in ("baseline", "fit"):
                summary = metrics(subset, check, method)
                breakdown[cluster][check][method] = {
                    "paths": summary["paths"], "median_abs_ps": summary["median_absolute_error_ps"],
                    "p95_abs_ps": summary["p95_absolute_error_ps"], "max_abs_ps": summary["max_absolute_error_ps"],
                    "optimistic_data_estimates": summary["optimistic_setup_or_hold_data_estimates"],
                }
    result = {"sampling_sha256": plan["request_sha256"], "predictions_sha256": digest(run / "predictions.json"),
              "paths_sha256": digest(run / "paths.tsv"), "connections_sha256": digest(run / "connections.tsv"),
              "calibration_sha256": plan["calibration_sha256"], "metrics": breakdown, "paths": rows}
    (run / "transfer-verification.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")


def calculate(args):
    run, build, replay = args.run, args.build, args.replay
    request = run / "paths-request.tsv"
    selected = records(request)
    cases = {row["case"]: row for row in selected}
    if args.apply_model:
        if len(selected) != len(cases):
            raise ValueError("Unexpected duplicate timing transfer cases")
        if args.mixed:
            expected = set(MIXED_CONNECTIONS)
            if args.clock_regions:
                expected.add("cross_clock_region")
            if {case["cohort"] for case in selected} != expected or any(
                    case["cohort"] != mixed_connection(case["vivado_launch"], case["vivado_capture"], args.clock_regions)
                    for case in selected):
                raise ValueError("Unexpected timing cohorts for the mixed CLB experiment")
            if args.clock_regions:
                for case in selected:
                    launch, _, _, _ = capture_slice(case["vivado_launch"])
                    capture, _, _, _ = capture_slice(case["vivado_capture"])
                    crossings = abs(clock_row(launch) - clock_row(capture))
                    group = f"{crossings}_clock_row_boundaries" if crossings else "far"
                    if case["separation_group"] != group:
                        raise ValueError(f"Unexpected clock row separation in {case['case']}")
        elif len(cases) != 51 or any(case["cohort"] != "transfer" for case in selected):
            raise ValueError("Expected the 51 prespecified timing transfer cases")
        sdf = sdf_delays(run / "open.sdf")
        open_paths = {name: open_path(sdf, case) for name, case in cases.items()}
        if args.phase == "verify":
            check_replay(build, replay, run)
            check_switches(replay, run, cases)
        transfer(args, cases, open_paths)
        return
    replay_manifest = check_replay(build, replay, run)
    if len(selected) != len(cases) or len(cases) != 102 or any(row["cohort"] not in COHORTS for row in selected):
        raise ValueError("Expected the 102 prespecified timing cases")
    measured = records(run / "paths.tsv")
    observed = {(row["case"], row["check"]): row for row in measured}
    if len(measured) != 2 * len(cases) or observed.keys() != {(name, check) for name in cases for check in CHECKS}:
        raise ValueError("Expected setup and hold timing for each selected path")
    check_switches(replay, run, cases)
    sdf = sdf_delays(run / "open.sdf")
    open_paths = {name: open_path(sdf, case) for name, case in cases.items()}
    models = {check: fit(check, cases, open_paths, run, observed) for check in CHECKS}
    plan = {"design_request_sha256": digest(request), "open_sdf_sha256": digest(run / "open.sdf"),
            "verified_replay_sha256": digest(replay_manifest),
            "proof_scope": "Data propagation, per-corner clock-to-Q and LUT pin medians plus affine route-delay fits",
            "model": models, "estimates_ps": {name: {check: model_delay(case, open_paths[name], model)
                                                     for check, model in models.items()} for name, case in cases.items()}}
    predictions = run / "timing-predictions.json"
    if args.phase == "predict":
        with predictions.open("x") as output:
            output.write(json.dumps(plan, indent=2, sort_keys=True) + "\n")
        return
    if json.loads(predictions.read_text()) != plan:
        raise ValueError("The held-out timing predictions differ from the calibration")
    rows, statistics = compare(run, cases, observed, open_paths, plan)
    record = {**plan, "predictions_sha256": digest(predictions), "per_path": rows, "metrics": statistics}
    (run / "timing-fit-evidence.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "predict", "verify"))
    for name in ("run", "build", "replay"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--database", type=Path, default=xc7target.database(Path.home() / "openxc7"))
    parser.add_argument("--apply-model", type=Path, help="check the existing calibration on a separate placed CLB build")
    parser.add_argument("--mixed", action="store_true", help="sample both cross-column and within-column paths")
    parser.add_argument("--clock-regions", action="store_true", help="sample a separate cohort of paths crossing clock rows")
    args = parser.parse_args()
    if args.clock_regions and not args.mixed:
        parser.error("the cross-region timing cohort requires --mixed")
    if args.mixed and not args.apply_model:
        parser.error("mixed timing paths require the existing calibration model")
    if args.phase == "prepare":
        prepare(args.build, args.replay, args.run, args.database, args.apply_model is not None, args.mixed, args.clock_regions)
    else:
        calculate(args)


if __name__ == "__main__":
    main()
