#!/usr/bin/env python3
"""Check that exporting cell delay ranges preserves a routed OpenXC7 build."""

import argparse
import csv
import json
from pathlib import Path
from statistics import median

from fixed_route_timing import sdf_delays
from prjxray_corrections import PART, digest


def holdout_distances(run, original, ranged):
    with (run / "paths-request.tsv").open() as stream:
        cases = {row["case"]: row for row in csv.DictReader(stream, delimiter="\t")}
    verification = run / "transfer-verification.json"
    reference = json.loads(verification.read_text())
    results = []
    for row in reference["paths"]:
        if row["check"] != "hold":
            continue
        path = cases[row["case"]]
        launch, lut, capture, pin = (path[key] for key in ("launch", "lut", "capture", "lut_pin"))
        keys = ((launch, "CK", "Q"), (lut, pin, "O6"), ("", f"{launch}/Q", f"{lut}/{pin}"),
                ("", f"{lut}/O6", f"{capture}/D"))
        previous = sum(max(edge[2] for edge in original[key]) for key in keys)
        if previous != row["baseline_ps"]:
            raise ValueError(f"The original path delay differs from the verified holdout at {row['case']}")
        earliest = sum(min(edge[0] for edge in ranged[key]) for key in keys)
        results.append((previous, earliest, row["reference_ps"]["data"]))
    return {"paths": len(results), "reference_sha256": digest(verification),
            "prior_median_distance_ps": median(abs(old - native) for old, _, native in results),
            "early_bound_median_distance_ps": median(abs(low - native) for _, low, native in results),
            "scope": "Distance from Vivado fast-corner data path delay"}


def verify(original, patched, holdout):
    fasm_hash = digest(original / "design.fasm")
    if fasm_hash != digest(patched / "design.fasm"):
        raise ValueError("The timing change altered the open FASM")
    timing_hash = digest(original / "timing.json")
    if timing_hash != digest(patched / "timing.json"):
        raise ValueError("The timing change altered the nextpnr timing summary")
    original_routed, patched_routed = (folder / "routed.json" for folder in (original, patched))
    if json.loads(original_routed.read_text())["modules"] != json.loads(patched_routed.read_text())["modules"]:
        raise ValueError("The timing change altered the routed modules")
    old_sdf, new_sdf = (folder / "route.sdf" for folder in (original, patched))
    old, new = sdf_delays(old_sdf), sdf_delays(new_sdf)
    if old.keys() != new.keys():
        raise ValueError("The exported SDF arc inventory changed")
    for key, values in old.items():
        for prior, current in zip(values, new[key], strict=True):
            if prior[2] != current[2] or not current[0] <= current[1] <= current[2] or current[0] > prior[0]:
                raise ValueError(f"Unexpected timing range for {key}")
    result = {"part": PART, "fasm_sha256": fasm_hash, "timing_summary_sha256": timing_hash,
              "stock_routed_sha256": digest(original_routed), "patched_routed_sha256": digest(patched_routed),
              "stock_sdf_sha256": digest(old_sdf), "patched_sdf_sha256": digest(new_sdf),
              "timing_arcs": len(old), "ranges_recovered": sum(old[key] != new[key] for key in old)}
    if holdout is not None:
        result["holdout_early_bound"] = holdout_distances(holdout, old, new)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("patched", type=Path)
    parser.add_argument("--holdout", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.original, args.patched, args.holdout), sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
