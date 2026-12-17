#!/usr/bin/env python3
"""Verify the PHASER_REF powerdown inversion bit with the input driven."""

import argparse
import csv
from functools import partial
import json
from pathlib import Path
import re

from compare_fasm_replay import coordinate, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


REGION_ADDEND = -0x00400000


def compare(run, region, read):
    reference, sweep = run / "reference", run / "sweep"
    site = f"PHASER_REF_X1Y{region}"
    source = (reference / "probe.v").read_text()
    cell = re.search(r"\bPHASER_REF\s+reference\s*\((.*?)\);", source, re.DOTALL)
    if f'LOC = "{site}"' not in source or not cell or not re.search(r"\.PWRDWN\s*\(switch0\)", cell[1]):
        raise ValueError(f"The reference in {run} must drive the placed PHASER_REF powerdown input")
    with (sweep / "settings.tsv").open() as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    expected = [{"case": label, "site": site, "IS_PWRDWN_INVERTED": f"1'b{value}"}
                for value, label in enumerate(("base", "inverted"))]
    if rows != expected or (sweep / "settings.tsv").read_bytes() != (sweep / "controls.tsv").read_bytes():
        raise ValueError(f"Unexpected PHASER reference settings in {run}")
    base, inverted = (sweep / name for name in ("base.bit", "inverted.bit"))
    baseline = read(base)
    if baseline != read(reference / "reference.bit"):
        raise ValueError(f"The baseline frame data changed before the powerdown sweep in {run}")
    observed = to_absolute(changes(baseline, read(inverted)))
    if len(observed) != 1 or not all(observed.values()):
        raise ValueError(f"The powerdown inversion did not set one bit in {run}")
    counts = route_counts(reference / "route-status.rpt")
    summary = {"part": PART, "site": site, "live_powerdown_port": "switch0", "baseline_sha256": digest(base),
               "inverted_sha256": digest(inverted), "complete_signed_delta": observed}
    provenance = {"source_sha256": digest(reference / "probe.v"), "checkpoint_sha256": digest(reference / "reference.dcp"),
                  "native_settings_sha256": digest(sweep / "settings.tsv"), "route_counts": counts}
    return summary, provenance


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("predictions", type=Path)
    parser.add_argument("--predict", action="store_true")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    read = partial(read_stream, args.openxc7, part)
    lower, lower_inputs = compare(args.run / "region-0", 0, read)
    lower_coord, = lower["complete_signed_delta"]
    frame, word, bit = coordinate(lower_coord)
    upper_coord = f"{int(frame, 16) + REGION_ADDEND:08x}_{word:03d}_{bit:02d}"
    plan = {"lower": lower, "predicted_upper_signed_delta": {upper_coord: 1}}
    if args.predict:
        with args.predictions.open("x") as stream:
            stream.write(json_text(plan))
        return
    if plan != json.loads(args.predictions.read_text()):
        raise ValueError("The lower reference does not reproduce the sealed prediction")
    upper, upper_inputs = compare(args.run / "region-1", 1, read)
    if upper["complete_signed_delta"] != plan["predicted_upper_signed_delta"]:
        raise ValueError("The upper reference does not match the complete signed frame prediction")
    result = {**TOOL, **plan, "status": "controlled-phaser-ref-live-powerdown-verified", "upper": upper,
              "scope": "PHASER_REF powerdown driven by a live input, with routed nets and cell placements fixed",
              "predictions_sha256": digest(args.predictions), "lower_inputs": lower_inputs, "upper_inputs": upper_inputs,
              "region_frame_addend": f"-0x{-REGION_ADDEND:08x}",
              "controlled_frame_masks": compact_masks(map(coordinate, (lower_coord, upper_coord))),
              "native_driver_sha256": digest(Path(__file__).with_name("sweep_hardblock_attributes.tcl")),
              "verifier_sha256": digest(Path(__file__))}
    print(json_text(result), end="")


if __name__ == "__main__":
    main()
