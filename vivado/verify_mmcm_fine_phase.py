#!/usr/bin/env python3
"""Verify the shared enable and per-counter fine-phase fields at both MMCM sites."""

import argparse
import csv
from functools import partial
import json
from pathlib import Path

from compare_fasm_replay import coordinate, position, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


SINGLES = {f"fine{index}": f"CLKOUT{index}_USE_FINE_PS TRUE" for index in range(7)}
SINGLES["feedback_fine"] = "CLKFBOUT_USE_FINE_PS TRUE"
MIXED = {
    "base": (),
    "even_outputs": ("fine0", "fine2", "fine4", "fine6"),
    "odd_and_feedback": ("fine1", "fine3", "fine5", "feedback_fine"),
}
UPPER = {**SINGLES, **{case: " ".join(SINGLES[name] for name in names) for case, names in MIXED.items()}}
LOWER_MIXED = ("fine1", "fine5", "feedback_fine")


def status_table(directory):
    with (directory / "settings.tsv").open() as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    table = {row["case"]: row for row in rows}
    if len(table) != len(rows):
        raise ValueError(f"Duplicate MMCM phase control rows in {directory}")
    return table


def measure(directory, settings, read, base):
    table = status_table(directory)
    result = {}
    for name, requested in settings.items():
        if table[name] != {"case": name, "settings": requested, "status": "generated"}:
            raise ValueError(f"The effective MMCM control changed in {directory}/{name}")
        path = directory / f"{name}.bit"
        result[name] = {"signed_delta": to_absolute(changes(base, read(path))), "bitstream_sha256": digest(path)}
    return result


def transferred(delta):
    result = {}
    for key, value in delta.items():
        frame, word, bit = coordinate(key)
        result[position((f"{int(frame, 16) - 0x00400000:08x}", word, bit))] = value
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("discovery", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("upper_reference", type=Path)
    parser.add_argument("--predict", action="store_true")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    read = partial(read_stream, args.openxc7, part)
    base = read(args.discovery / "base.bit")
    lower_mixed = {"waveform": " ".join(SINGLES[name] for name in LOWER_MIXED)}
    lower = measure(args.discovery, {**SINGLES, "base": "", **lower_mixed}, read, base)
    if lower["base"]["signed_delta"]:
        raise ValueError("Unexpected lower MMCM baseline")
    fields = {name: lower[name]["signed_delta"] for name in SINGLES}
    common, = set.intersection(*(set(delta) for delta in fields.values()))
    if (len(set.union(*(set(delta) for delta in fields.values()))) != 9
            or any(len(delta) != 2 or set(delta.values()) != {1} for delta in fields.values())):
        raise ValueError("The lower phase controls did not isolate one shared and eight per-output fields")
    observed_mixed = {key: value for name in LOWER_MIXED for key, value in fields[name].items()}
    if observed_mixed != lower["waveform"]["signed_delta"]:
        raise ValueError("The lower mixed fine phase controls do not compose")
    sequences = {**{name: (name,) for name in SINGLES}, **MIXED}
    expected = {case: transferred({key: value for name in names for key, value in fields[name].items()})
                for case, names in sequences.items()}
    plan = {"part": PART, "shared_enable_lower": common,
            "control_bitstreams_sha256": {name: lower[name]["bitstream_sha256"] for name in SINGLES},
            "lower_base_sha256": lower["base"]["bitstream_sha256"], "lower_deltas": fields,
            "upper_checkpoint_sha256": digest(args.upper_reference / "reference.dcp"),
            "predicted_upper_signed_deltas": expected}
    upper = args.run / "upper"
    controls = "".join(f"{name}\t{settings}\n" for name, settings in UPPER.items())
    if args.predict:
        upper.mkdir(parents=True)
        (upper / "controls.tsv").write_text(controls)
        with (args.run / "predictions.json").open("x") as stream:
            stream.write(json_text(plan))
        return
    if (json.loads((args.run / "predictions.json").read_text()) != plan
            or (upper / "controls.tsv").read_text() != controls):
        raise ValueError("The MMCM phase prediction or transfer matrix changed")
    measured = measure(upper, UPPER, read, read(args.upper_reference / "reference.bit"))
    if {name: row["signed_delta"] for name, row in measured.items()} != expected:
        raise ValueError("A complete upper MMCM fine phase delta differs from its sealed prediction")
    masks = {coordinate(key) for cases in (lower, measured) for row in cases.values() for key in row["signed_delta"]}
    proof = {**TOOL, **plan, "status": "controlled-mmcm-fine-phase-transferred", "lower": lower, "upper": measured,
             "scope": "Fine phase controls for seven connected MMCM outputs and feedback at two fixed routed sites",
             "positions": len(masks), "controlled_frame_masks": compact_masks(masks),
             "predictions_sha256": digest(args.run / "predictions.json"),
             "upper_route_counts": route_counts(args.upper_reference / "route-status.rpt"),
             "native_driver_sha256": digest(Path(__file__).with_name("mmcm_controls_sweep.tcl"))}
    print(json_text(proof), end="")


if __name__ == "__main__":
    main()
