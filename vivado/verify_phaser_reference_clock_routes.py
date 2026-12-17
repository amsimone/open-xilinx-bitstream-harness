#!/usr/bin/env python3
"""Verify fixed-endpoint PHASER reference-clock channel transfers."""

import argparse
import csv
from functools import partial
import json
from pathlib import Path
import re

from compare_fasm_replay import coordinate, position, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


CASES = [(net, baseline, channel) for net, baseline in (("frequency_ref", 0), ("memory_ref", 3))
         for channel in (baseline, 1, 2)]


def measure(directory, reference, read):
    baseline = read(reference / "reference.bit")
    with (directory / "channels.tsv").open() as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    labels = [f"round-{index:02d}" for index in range(1, len(CASES) + 1)]
    expected = [{"case": label, "net": net, "old_channel": str(old), "new_channel": str(new)}
                for label, (net, old, new) in zip(labels, CASES, strict=True)]
    if rows != expected or (directory / "cases.txt").read_text().splitlines() != labels:
        raise ValueError(f"The route manifest is incomplete or changed in {directory}")
    result = {}
    for label, (net, old, new) in zip(labels, CASES, strict=True):
        image = directory / f"{label}.bit"
        before, after = (set((directory / f"{label}-{suffix}pips.txt").read_text().splitlines())
                         for suffix in ("before-", ""))
        routed = route_counts(directory / f"{label}-route.rpt")
        observed = to_absolute(changes(baseline, read(image)))
        amount = 4 if old != new else 0
        if (len(before - after) != amount or len(after - before) != amount
                or routed["nets with routing errors"] or routed["fully routed nets"] != routed["routable nets"]
                or routed.get("nets with fixed routing", 0) != int(old != new)
                or (bool(observed) != (old != new))):
            raise ValueError(f"Unexpected routing or frame data in {directory}/{label}")
        result[label] = {"net": net, "old_channel": old, "new_channel": new,
                         "removed_pips": sorted(before - after), "added_pips": sorted(after - before),
                         "complete_signed_delta": observed, "bitstream_sha256": digest(image), "routing": routed}
    return result


def transfer(case):
    delta = {}
    for key, value in case["complete_signed_delta"].items():
        frame, word, bit = coordinate(key)
        delta[position((f"{int(frame, 16) - 0x00400000:08x}", word, bit))] = value

    def pip(row):
        return re.sub(r"_X106Y(\d+)/", lambda match: f"_X106Y{int(match[1]) + 52}/", row)

    return {"complete_signed_delta": delta, "removed_pips": sorted(map(pip, case["removed_pips"])),
            "added_pips": sorted(map(pip, case["added_pips"]))}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("work", type=Path)
    parser.add_argument("lower", type=Path)
    parser.add_argument("upper", type=Path)
    parser.add_argument("--predict", action="store_true")
    args = parser.parse_args()
    toolchain = Path.home() / "openxc7"
    part = xc7target.database(toolchain) / PART / "part.yaml"
    read = partial(read_stream, toolchain, part)
    lower = measure(args.work / "lower", args.lower, read)
    predicted = {label: transfer(case) for label, case in lower.items()}
    plan = {**TOOL, "lower": lower, "predicted_upper": predicted,
            "lower_checkpoint_sha256": digest(args.lower / "reference.dcp"),
            "upper_checkpoint_sha256": digest(args.upper / "reference.dcp")}
    plan_path = args.work / "predictions.json"
    if args.predict:
        with plan_path.open("x") as stream:
            stream.write(json_text(plan))
        return
    if plan != json.loads(plan_path.read_text()):
        raise ValueError("The lower cases changed since the upper predictions were sealed")
    upper = measure(args.work / "upper", args.upper, read)
    for label, fields in predicted.items():
        observed = {name: upper[label][name] for name in fields}
        if observed != fields:
            raise ValueError(f"Upper {label} changed beyond predicted PIPs or frame data: {observed}")
    positions = {coordinate(key) for region in (lower, upper) for case in region.values()
                 for key in case["complete_signed_delta"]}
    result = {**plan, "status": "controlled-phaser-reference-clock-routes-transferred", "upper": upper,
              "positions": len(positions), "controlled_frame_masks": compact_masks(positions),
              "scope": "Fixed-endpoint MMCM to PHASER reference clock routes measured as joint rebuffer channel changes",
              "predictions_sha256": digest(plan_path)}
    print(json_text(result), end="")


if __name__ == "__main__":
    main()
