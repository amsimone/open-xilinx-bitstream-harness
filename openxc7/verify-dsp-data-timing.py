#!/usr/bin/env python3
"""Compare data-net delays on the three fixed registered-DSP routes."""

import argparse
import csv
import json
from pathlib import Path
import sys

from fixed_route_timing import sdf_delays
from prjxray_corrections import PART, digest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vivado"))

from compare_fasm_replay import coordinate, route_counts
from slicem_wide_ram import TOOL, read_stream
from verify_directed_routes import PIP
import xc7target


ENDPOINTS = {
    "launch_a": (("launch_a_reg/Q", "lane.kernel/A0"), ("launch_a_reg/Q", "lane/kernel/A[0]")),
    "launch_b": (("launch_b_reg/Q", "lane.kernel/B0"), ("launch_b_reg/Q", "lane/kernel/B[0]")),
    "product_lsb": (("lane.kernel/P0", "capture_reg/D"), ("lane/kernel/P[0]", "capture_reg/D")),
}
DSP_TERMINALS = {
    "launch_a": "DSP_IMUX23_0->DSP_0_A0",
    "launch_b": "DSP_IMUX22_0->DSP_0_B0",
    "product_lsb": "DSP_0_P0->DSP_LOGIC_OUTS_B21_0",
}


def read_features(path):
    with path.open() as stream:
        return {row["feature"]: row for row in csv.DictReader(stream, delimiter="\t")}


def verify(open_run, open_sdf, native_run, tool):
    part = xc7target.database(tool) / PART / "part.yaml"
    ledgers = read_features(open_run / "feature-ledger.tsv")
    bitstreams = (open_run / "design.bit", native_run / "reference.bit")
    configured = [read_stream(tool, part, path) for path in bitstreams]
    route_report = native_run / "route-status.rpt"
    counts = route_counts(route_report)
    if counts.get("nets with fixed routing") != len(ENDPOINTS):
        raise ValueError("The native design does not have the expected three fixed routes")
    physical = native_run / "fixed-routes.tsv"
    with physical.open() as source:
        routes = list(csv.DictReader(source, delimiter="\t"))
    if len(routes) != len(ENDPOINTS) or {r["net"] for r in routes} != ENDPOINTS.keys():
        raise ValueError("Unexpected fixed data routes in the native report")

    native_sdf = {corner: native_run / f"native-{corner}.sdf" for corner in ("fast", "slow")}
    delay = {corner: sdf_delays(path) for corner, path in native_sdf.items()}
    open_delays = sdf_delays(open_sdf)
    data_routes = {}
    for route in routes:
        name = route["net"]
        matched, positions, terminals = [], set(), []
        for pip in route["actual_pips"].split(","):
            tile, kind, source, sink = PIP.fullmatch(pip).groups()
            feature = f"{tile}.{sink}.{source}"
            if feature not in ledgers:
                if kind != "DSP_R" or pip.rsplit(".", 1)[-1] != DSP_TERMINALS[name]:
                    raise ValueError(f"The native data route uses a different switch: {pip}")
                terminals.append(pip)
                continue
            matched.append(feature)
            for field in filter(None, ledgers[feature]["frame_bits"].split(";")):
                label, expected = field.split("=")
                if any((coordinate(label) in data) != (expected == "1") for data in configured):
                    raise ValueError(f"Open and native route assignments differ at {label}")
                positions.add(label)
        if len(terminals) != 1 or not positions:
            raise ValueError(f"Incomplete fixed route verification at {name}")
        open_pins, native_pins = ENDPOINTS[name]
        open_data = open_delays["", *open_pins]
        fast = delay["fast"]["", *native_pins]
        slow = delay["slow"]["", *native_pins]
        open_min = min(edge[0] for edge in open_data)
        open_max = max(edge[2] for edge in open_data)
        fast_min = min(edge[0] for edge in fast)
        slow_max = max(edge[2] for edge in slow)
        data_routes[name] = {
            "open_pins": list(open_pins), "native_pins": list(native_pins),
            "native_nodes": route["actual_nodes"].split(","),
            "verified_open_features": matched, "matched_positions": sorted(positions),
            "native_dsp_terminal": terminals[0], "open_rise_and_fall_ps": open_data,
            "native_fast_rise_and_fall_ps": fast, "native_slow_rise_and_fall_ps": slow,
            "open_min_minus_native_fast_min_ps": round(open_min - fast_min, 1),
            "open_max_minus_native_slow_max_ps": round(open_max - slow_max, 1),
        }
    return {
        **TOOL, "status": "fixed-dsp-data-route-delays-compared",
        "scope": "Three matched DSP data routes with independently routed clocks",
        "data_routes": data_routes, "native_route_counts": counts,
        "native_fixed_routes_sha256": digest(physical), "native_route_status_sha256": digest(route_report),
        "feature_ledger_sha256": digest(open_run / "feature-ledger.tsv"), "open_sdf_sha256": digest(open_sdf),
        "bitstreams_sha256": {key: digest(p) for key, p in zip(("open", "native"), bitstreams, strict=True)},
        "native_sdf_sha256": {corner: digest(path) for corner, path in native_sdf.items()},
        "verifier_sha256": digest(Path(__file__)), "timing_parser_sha256": digest(Path(__file__).with_name("fixed_route_timing.py")),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("open_run", "open_sdf", "native_run"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    print(json.dumps(verify(args.open_run, args.open_sdf, args.native_run, args.openxc7), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
