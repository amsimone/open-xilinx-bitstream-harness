#!/usr/bin/env python3
"""Test individual XADC output connections for dedicated frame assignments."""

import argparse
import csv
import json
from pathlib import Path

from prjxray.db import Database

from compare_fasm_replay import position, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_directed_routes import PIP
from verify_imux_bank import changed_fields
from verify_io_differential_slots import changes, to_absolute
import xc7target


TILE = "MONITOR_BOT_X46Y79"
OUTPUTS = (
    [f"DO[{index}]" for index in range(16)] + ["DRDY"]
    + [f"ALM[{index}]" for index in range(8)]
    + [f"CHANNEL[{index}]" for index in range(5)]
    + ["BUSY", "EOC", "EOS", "JTAGBUSY", "JTAGLOCKED", "JTAGMODIFIED", "OT"]
)


def predict(run, reference, grid, baseline):
    baseline_pips = run / "baseline-pips.txt"
    before = set(baseline_pips.read_text().splitlines())
    with (run / "endpoints.tsv").open() as stream:
        endpoints = list(csv.DictReader(stream, delimiter="\t"))
    labels = {port: f"round-{index:02d}" for index, port in enumerate(OUTPUTS, 1)}
    cases = [row["case"] for row in endpoints]
    if (not cases or len(cases) != len(set(cases)) or any(labels.get(row["output"]) != row["case"] for row in endpoints)
            or (run / "cases.txt").read_text().splitlines() != cases):
        raise ValueError("The saved XADC case order differs from the bitstream plan")

    plan = {}
    for row in endpoints:
        case = row["case"]
        pips = run / f"{case}-pips.txt"
        after = set(pips.read_text().splitlines())
        monitor = {pip for pip in before ^ after if pip.startswith("MONITOR_BOT_")}
        if len(monitor) != 1 or monitor & after:
            raise ValueError(f"Expected exactly one removed monitor connection in {case}")
        (removed,) = monitor
        tile, kind, source, sink = PIP.fullmatch(removed).groups()
        expected_source = "MONITOR_" + row["output"].replace("[", "").replace("]", "")
        if tile != TILE or source != expected_source:
            raise ValueError(f"Unexpected monitor connection in {case}: {removed}")
        delta, lut_routes = changed_fields(grid, baseline, before - monitor, after)
        if not delta or lut_routes:
            raise ValueError(f"Expected only surrounding routing changes in {case}")
        plan[case] = {**row, "feature": f"{kind}.{sink}.{source}", "removed_monitor_pip": removed,
                      "complete_signed_delta": {position(coord): int(value) for coord, value in sorted(delta.items())},
                      "route_counts": route_counts(run / f"{case}-route.rpt"), "pips_sha256": digest(pips),
                      "checkpoint_sha256": digest(run / f"{case}.dcp")}
    return {**TOOL, "tile": TILE, "baseline_bitstream_sha256": digest(reference), "cases": plan,
            "baseline_pips_sha256": digest(baseline_pips), "baseline_route_counts": route_counts(run / "baseline-route.rpt")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("predict", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("reference_bitstream", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--case", action="append", help="Check a particular case from a sealed sweep")
    parser.add_argument("--route-driver", type=Path, default=Path(__file__).with_name("xadc_output_routes.tcl"))
    args = parser.parse_args()
    repository = xc7target.database(args.openxc7)
    part = repository / PART / "part.yaml"
    grid = Database(repository, PART).grid()
    baseline = read_stream(args.openxc7, part, args.reference_bitstream)
    plan = predict(args.run, args.reference_bitstream, grid, baseline)
    sealed = args.run / "predictions.json"
    if args.phase == "predict":
        if args.case:
            parser.error("case selection applies to verification")
        with sealed.open("x") as stream:
            stream.write(json_text(plan))
        return
    if json.loads(sealed.read_text()) != plan:
        raise ValueError("The XADC route predictions differ from the sealed plan")
    if args.case:
        if not set(args.case) <= plan["cases"].keys():
            parser.error("requested an XADC case absent from the sealed plan")
        plan["cases"] = {case: record for case, record in plan["cases"].items() if case in args.case}
    for case, record in plan["cases"].items():
        image = args.run / f"{case}.bit"
        measured = to_absolute(changes(baseline, read_stream(args.openxc7, part, image)))
        if measured != record["complete_signed_delta"]:
            raise ValueError(f"The complete XADC output route delta differs in {case}: {measured}")
        record["bitstream_sha256"] = digest(image)
    result = {**plan, "status": "controlled-xadc-output-routes-verified",
              "scope": "Each selected XADC output route is removed while keeping other MONITOR_BOT connections active",
              "no_direct_bits_in_scope": sorted(row["feature"] for row in plan["cases"].values()),
              "predictions_sha256": digest(sealed),
              "native_route_driver_sha256": digest(args.route_driver),
              "verifier_sha256": digest(Path(__file__))}
    print(json_text(result), end="")


if __name__ == "__main__":
    main()
