#!/usr/bin/env python3
"""Verify individual XADC input removals with complete signed frame comparisons."""

import argparse
import csv
import json
from pathlib import Path
import re

from prjxray.db import Database

from compare_fasm_replay import position, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_directed_routes import PIP
from verify_imux_bank import changed_fields
from verify_io_differential_slots import changes, to_absolute
import xc7target


TILE = "MONITOR_BOT_X46Y79"


def predict(run, reference, grid, baseline):
    baseline_pips = run / "baseline-pips.txt"
    before = set(baseline_pips.read_text().splitlines())
    with (run / "endpoints.tsv").open() as stream:
        controls = list(csv.DictReader(stream, delimiter="\t"))
    labels = [row["case"] for row in controls]
    inputs = {row["monitor_input"] for row in controls}
    if (not labels or len(inputs) != len(labels) or len(set(labels)) != len(labels)
            or any(re.fullmatch(r"round-[0-9]+", label) is None for label in labels)):
        raise ValueError("Expected a unique native checkpoint per monitored input")
    if (run / "cases.txt").read_text().splitlines() != labels:
        raise ValueError("The native checkpoint list differs from the XADC input controls")
    cases = {}
    for row in controls:
        case = row["case"]
        path = run / f"{case}-pips.txt"
        after = set(path.read_text().splitlines())
        monitor = {pip for pip in before ^ after if pip.startswith("MONITOR_BOT_")}
        feature = None
        if monitor:
            (removed,) = monitor
            tile, kind, source, sink = PIP.fullmatch(removed).groups()
            expected_sink = "MONITOR_" + row["monitor_input"].replace("[", "").replace("]", "")
            if removed not in before or tile != TILE or sink != expected_sink:
                raise ValueError(f"Unexpected monitor connection in {case}: {removed}")
            feature = f"{kind}.{sink}.{source}"
        elif before != after:
            raise ValueError(f"The candidate route remains active but other switches changed in {case}")
        delta, lut_routes = changed_fields(grid, baseline, before - monitor, after)
        if lut_routes:
            raise ValueError(f"Effective LUT routing changed in {case}")
        cases[case] = {**row, "removed_feature": feature, "pips_sha256": digest(path),
                       "complete_signed_delta": {position(coord): int(value) for coord, value in sorted(delta.items())},
                       "route_counts": route_counts(run / f"{case}-route.rpt")}
    return {**TOOL, "baseline_bitstream_sha256": digest(reference), "cases": cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("predict", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("reference_bitstream", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--route-driver", type=Path, default=Path(__file__).with_name("xadc_input_routes.tcl"))
    args = parser.parse_args()
    repository = xc7target.database(args.openxc7)
    part = repository / PART / "part.yaml"
    baseline = read_stream(args.openxc7, part, args.reference_bitstream)
    grid = Database(repository, PART).grid()
    plan = predict(args.run, args.reference_bitstream, grid, baseline)
    sealed = args.run / "predictions.json"
    if args.phase == "predict":
        with sealed.open("x") as output:
            output.write(json_text(plan))
        return
    if json.loads(sealed.read_text()) != plan:
        raise ValueError("The XADC input route predictions differ from the sealed plan")
    features = []
    for case, row in plan["cases"].items():
        image = args.run / f"{case}.bit"
        actual = to_absolute(changes(baseline, read_stream(args.openxc7, part, image)))
        if actual != row["complete_signed_delta"]:
            raise ValueError(f"The complete frame prediction differs in {case}: {actual}")
        if row["removed_feature"]:
            features.append(row["removed_feature"])
        row["bitstream_sha256"] = digest(image)
    result = {**plan, "status": "controlled-xadc-input-routes-verified", "tile": TILE,
              "no_direct_bits_in_scope": sorted(features), "predictions_sha256": digest(sealed),
              "baseline_pips_sha256": digest(args.run / "baseline-pips.txt"),
              "native_route_driver_sha256": digest(args.route_driver), "verifier_sha256": digest(Path(__file__))}
    print(json_text(result), end="")


if __name__ == "__main__":
    main()
