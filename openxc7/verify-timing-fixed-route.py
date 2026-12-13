#!/usr/bin/env python3
"""Compare routed timing on the Basys 3 FDRE-to-LUT-to-FDRE replay."""

import argparse
import csv
import json
from math import ceil
from pathlib import Path
import re
from statistics import median

from prjxray_corrections import PART, digest


VIVADO_PINS = {
    "launch0": ("CLBLL_L_X2Y14_SLICE_X0Y14_C5_FDRE", "I0"),
    "launch1": ("CLBLL_L_X2Y2_SLICE_X1Y2_B_FDRE", "I3"),
}
VIVADO_CAPTURE = "CLBLL_L_X2Y2_SLICE_X0Y2_A_FDRE"
VIVADO_LUT = "CLBLL_L_X2Y2_SLICE_X0Y2_ALUT/LUT6"
DELAY_LINE = re.compile(r"\((IOPATH|INTERCONNECT) ([^ ()]+) ([^ ()]+) \(([^ ()]+)\) \(([^ ()]+)\)\)")
DATA_PATH = re.compile(r"Data Path Delay:\s+([\d.]+)ns\s+\(logic ([\d.]+)ns.*?route ([\d.]+)ns")


def metadata(path):
    return dict(line.split("\t", 1) for line in path.read_text().splitlines())


def timing_rows(path):
    with path.open() as source:
        rows = list(csv.DictReader(source, delimiter="\t"))
    result = {(row["path"], row["check"]): row for row in rows}
    if len(rows) != 4 or result.keys() != {(cell, check) for cell in VIVADO_PINS for check in ("setup", "hold")}:
        raise ValueError("Expected one setup and hold measurement for each launch register")
    return result


def sdf_delays(path):
    """Read the unconditional scalar IOPATH and INTERCONNECT lines from these STA exports."""
    text = path.read_text()
    if not re.search(r"\(TIMESCALE\s+1\s*ps\s*\)", text):
        raise ValueError(f"Expected a picosecond SDF export in {path}")
    delays = {}
    instance = ""
    for line in text.splitlines():
        line = line.strip()
        if (match := re.fullmatch(r"\(INSTANCE\s*([^ ()]*)\)", line)):
            instance = match[1]
        elif (match := DELAY_LINE.fullmatch(line)):
            kind, start, end, rise, fall = match.groups()
            key = (instance if kind == "IOPATH" else "", start, end)
            if key in delays:
                raise ValueError(f"Duplicate delay arc {key} in {path}")
            delays[key] = [[float(value) for value in edge.split(":")] for edge in (rise, fall)]
    return delays


def open_data_path(delays, cells, launch, native_lut_pin):
    lut_in = f"A{int(native_lut_pin[1:]) + 1}"
    ports = cells["probe_lut"]["connections"]
    if (ports[lut_in] != cells[launch]["connections"]["Q"]
            or ports["O6"] != cells["capture"]["connections"]["D"]):
        raise ValueError("The LUT input mapping differs from the Vivado replay")
    entries = {
        "launch_clock_to_q": (launch, "CK", "Q"),
        "launch_to_lut_net": ("", f"{launch}/Q", f"probe_lut/{lut_in}"),
        "lut_input_to_output": ("probe_lut", lut_in, "O6"),
        "lut_to_capture_net": ("", "probe_lut/O6", "capture/D"),
    }
    result = {}
    for name, key in entries.items():
        values = {value for edge in delays[key] for value in edge}
        if len(values) != 1:
            raise ValueError(f"Unexpected edge-dependent nextpnr delay for {key}")
        result[name], = values
    return result


def checked_data_switches(replay, run):
    with (replay / "replay-feature-evidence.tsv").open() as source:
        evidence = {row["feature"]: row["replay_status"] for row in csv.DictReader(source, delimiter="\t")}
    expected = {
        f"{launch}_to_lut": (f"{cell}/Q", f"{VIVADO_LUT}/{pin}")
        for launch, (cell, pin) in VIVADO_PINS.items()
    }
    expected["lut_to_capture"] = (f"{VIVADO_LUT}/O", f"{VIVADO_CAPTURE}/D")
    connections = {name: [] for name in expected}
    local = "CLBLL_L_X2Y2.SLICEL_X0.AFFMUX.O6"
    if evidence.get(local) != "fixed_route_vivado_replay_matched":
        raise ValueError("Missing local LUT-to-register mux evidence")
    with (run / "route-pips.tsv").open() as source:
        for row in csv.DictReader(source, delimiter="\t"):
            name = row["connection"]
            if name not in expected:
                continue
            if (row["driver"], row["sink"]) != expected[name]:
                raise ValueError(f"The replay has a different physical data connection for {name}")
            if name == "lut_to_capture" and row["pip"] == "":
                connections[name].append(local)
                continue
            match = re.fullmatch(r"([^/]+)/[^.]+\.(.+?)->>?([^>]+)", row["pip"])
            if match is None:
                raise ValueError(f"Unrecognized switch {row['pip']} in {name}")
            tile, launch_wire, sink_wire = match.groups()
            feature = f"{tile}.{sink_wire}.{launch_wire}"
            if evidence.get(feature) not in {"fixed_route_vivado_replay_matched", "documented_no_direct_bits_always"}:
                raise ValueError(f"The data PIP {feature} differs from the open build")
            connections[name].append(feature)
    if any(not switches or len(set(switches)) != len(switches) for switches in connections.values()):
        raise ValueError("Missing or repeated data switches in the timing evidence")
    return {name: sorted(switches) for name, switches in connections.items()}


def picoseconds(value):
    return round(float(value) * 1000)


def reference_delays(content, lut_pin, check):
    (total, logic, route), = DATA_PATH.findall(content)
    arcs = {"launch_clock_to_q": "Prop_fdre_C_Q", "lut_input_to_output": f"Prop_lut6_{lut_pin}_O",
            "capture_constraint": f"{check.capitalize()}_fdre_C_D"}
    result = {name: picoseconds(value) for name, value in zip(("data", "logic", "routing"), (total, logic, route))}
    for name, arc in arcs.items():
        value, = re.findall(rf"\({arc}\)\s+(-?[\d.]+)\s", content)
        result[name] = picoseconds(value)
    skew, = re.findall(r"Clock Path Skew:\s+(-?[\d.]+)ns", content)
    result["clock_path_skew"] = picoseconds(skew)
    return result


def data_error_summary(paths, check):
    errors = sorted(abs(path["nextpnr_data_error_ps"]) for path in paths if path["check"] == check)
    return {"paths": len(errors), "median_absolute_error_ps": median(errors),
            "p95_absolute_error_ps_nearest_rank": errors[ceil(len(errors) * 0.95) - 1],
            "max_absolute_error_ps": errors[-1]}


def validate_evidence(build, replay, run):
    inputs = {"routed.json": "resynth-routed.json", "design.fasm": "resynth.fasm", "timing.json": "fitted-baseline.json"}
    previous = json.loads((build / "build-ledger.json").read_text())
    for original, repeated in inputs.items():
        expected = previous["artifacts_sha256"][original]
        if digest(build / original) != expected or digest(run / repeated) != expected:
            raise ValueError(f"The nextpnr SDF build changed {original}")
    audit = json.loads((replay / "replay-verification.json").read_text())
    for key, path in {
        "build_feature_ledger_sha256": build / "feature-ledger.tsv",
        "open_bitstream_sha256": build / "design.bit",
        "vivado_replay_bitstream_sha256": replay / "replay.bit",
        "replay_feature_evidence_sha256": replay / "replay-feature-evidence.tsv",
        "vivado_route_status_sha256": run / "route-status.rpt",
    }.items():
        if audit[key] != digest(path):
            raise ValueError(f"Replay evidence differs for {path}")
    if audit["unresolved_open_only_positions"] or audit["unresolved_replay_only_positions"]:
        raise ValueError("The Vivado replay has unresolved frame differences")
    log = (run / "native.log").read_text()
    checkpoints = re.findall(r"^Command: open_checkpoint (.+)$", log, re.MULTILINE)
    if checkpoints != [str((replay / "replay.dcp").resolve())] or "Exiting Vivado" not in log:
        raise ValueError("The timing export used a different checkpoint")
    return audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("build", "replay", "run"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    driver = Path(__file__).resolve().parent.parent / "vivado/timing_fixed_route.tcl"
    audit = validate_evidence(args.build, args.replay, args.run)
    switches = checked_data_switches(args.replay, args.run)
    module, = json.loads((args.build / "routed.json").read_text())["modules"].values()
    cells = module["cells"]
    open_delays = sdf_delays(args.run / "open.sdf")
    paths = []
    reports = []
    for (name, check), row in sorted(timing_rows(args.run / "paths.tsv").items()):
        launch, lut_pin = VIVADO_PINS[name]
        expected_corner = "Slow" if check == "setup" else "Fast"
        if (row["startpoint"], row["endpoint"], row["corner"]) != (f"{launch}/C", f"{VIVADO_CAPTURE}/D", expected_corner):
            raise ValueError(f"The {name} {check} timing result used different endpoints or corner")
        report = f"{name}-{check}.rpt"
        reports.append(report)
        content = (args.run / report).read_text()
        if f"{VIVADO_LUT}/O" not in content:
            raise ValueError(f"Expected a single path through the LUT in {report}")
        native = reference_delays(content, lut_pin, check)
        if (native["data"] != picoseconds(row["datapath_ns"])
                or abs(native["data"] - native["logic"] - native["routing"]) > 1
                or abs(native["logic"] - native["launch_clock_to_q"] - native["lut_input_to_output"]) > 1):
            raise ValueError(f"The detailed Vivado report and path table disagree for {name} {check}")
        native["slack"] = picoseconds(row["slack_ns"])
        open_arcs = open_data_path(open_delays, cells, name, lut_pin)
        open_total = sum(open_arcs.values())
        paths.append({"launch": name, "check": check, "vivado_corner": expected_corner.lower(),
                      "vivado_ps": native,
                      "nextpnr_ps": {"data": open_total, "arcs": open_arcs},
                      "nextpnr_data_error_ps": open_total - native["data"]})
    record = {"part": PART, "vivado_version": "2026.2", "vivado_build": 6713330,
              "nextpnr": metadata(args.build / "build.tsv")["nextpnr"],
              "scope": "Data path delay on a single fixed-route replay, with reference setup and hold checks",
              "status": "fixed-route-timing-baseline", "hardware": "pending", "paths": paths,
              "data_switches": switches,
              "nextpnr_has_distinct_data_corners_for_fixture": False,
              "data_error_by_check": {check: data_error_summary(paths, check) for check in ("setup", "hold")},
              "false_passes_against_vivado": None,
              "false_passes_missing_evidence": "Comparable nextpnr setup and hold slack and a violating reference path",
              "replay_routes": audit["vivado_replay_routes"],
              "checkpoint_sha256": digest(args.replay / "replay.dcp"),
              "replay_verification_sha256": digest(args.replay / "replay-verification.json"),
              "vivado_driver_sha256": digest(driver),
              "open_routed_sha256": digest(args.build / "routed.json"),
              "timing_artifacts_sha256": {name: digest(args.run / name) for name in
                                          ("paths.tsv", "route-pips.tsv", "slow.sdf", "fast.sdf", "open.sdf", *reports)}}
    print(json.dumps(record, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
