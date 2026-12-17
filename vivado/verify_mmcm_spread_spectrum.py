#!/usr/bin/env python3
"""Verify the fixed-route MMCM spread-spectrum profiles in both Basys 3 regions."""

import argparse
import csv
import json
from pathlib import Path

from compare_fasm_replay import coordinate, position
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


CONTROLS = {
    "low_bandwidth": "base", "center_high": "low_bandwidth", "center_low": "center_high",
    "down_high": "center_high", "down_low": "center_high", "spread_period": "center_high",
    "spread_and_fine": "center_high",
}


def profiles(run, read):
    with (run / "settings.tsv").open() as table:
        settings = list(csv.DictReader(table, delimiter="\t"))
    requested = "".join(f"{row['case']}\t{row['settings']}\n" for row in settings)
    if (requested != (run / "controls.tsv").read_text() or any(row["status"] != "generated" for row in settings)
            or {row["case"] for row in settings} != {"base", *CONTROLS}):
        raise ValueError(f"The spread-spectrum sweep differs from the requested legal controls in {run}")
    images = {row["case"]: run / f"{row['case']}.bit" for row in settings}
    values = {name: read(path) for name, path in images.items()}
    return {name: {"signed_delta": to_absolute(changes(values[parent], values[name])),
                   "comparison_case": parent, "reference_bitstream_sha256": digest(images[parent]),
                   "bitstream_sha256": digest(images[name])} for name, parent in CONTROLS.items()}


def period_profiles(run, read):
    with (run / "settings.tsv").open() as table:
        settings = list(csv.DictReader(table, delimiter="\t"))
    requested = "".join(f"{row['case']}\t{row['settings']}\n" for row in settings)
    if requested != (run / "controls.tsv").read_text() or any(row["status"] != "generated" for row in settings):
        raise ValueError(f"The modulation period sweep differs from the requested legal controls in {run}")
    base = settings[0]
    if base["case"] != "base" or base["settings"] != "BANDWIDTH LOW SS_EN TRUE SS_MODE CENTER_HIGH":
        raise ValueError(f"Expected the default-period CENTER_HIGH baseline first in {run}")
    reference = read(run / "base.bit")
    result = {"base": {}}
    for row in settings[1:]:
        mode, period = row["case"].split("_")
        if row["settings"] != f"BANDWIDTH LOW SS_EN TRUE SS_MODE {mode.upper()}_HIGH SS_MOD_PERIOD {period}":
            raise ValueError(f"Unexpected modulation period settings for {row['case']}")
        result[row["case"]] = to_absolute(changes(reference, read(run / f"{row['case']}.bit")))
    return {line.split("\t", 1)[0]: line.split("\t", 1)[1] for line in requested.splitlines()}, result


def verify_period_transfer(args, read):
    plan = json.loads(args.predictions.read_text())
    lower_settings, lower = period_profiles(args.lower, read)
    upper_settings, upper = period_profiles(args.upper, read)
    if digest(args.lower / "controls.tsv") != plan["lower_controls_sha256"] or lower != plan["known_lower_all_profiles"]:
        raise ValueError("The lower modulation period sweep differs from the sealed source profiles")
    if any(lower_settings.get(name) != value for name, value in upper_settings.items()):
        raise ValueError("The upper cases must repeat settings measured in the lower region")
    if " MMCME2_ADV_X1Y0" not in (args.lower / "vivado.log").read_text() or \
            " MMCME2_ADV_X1Y1" not in (args.upper / "vivado.log").read_text():
        raise ValueError("Expected the lower MMCM at X1Y0 and the held-out upper MMCM at X1Y1")
    sealed = set(plan["upper_predicted_signed_deltas"])
    if set(upper) != sealed or len(sealed - {"base"}) == 0:
        raise ValueError("The upper sweep must contain every sealed case and at least one period change: "
                         f"missing {sorted(sealed - set(upper))}, unplanned {sorted(set(upper) - sealed)}")
    for run, checkpoint in ((args.lower, args.lower_checkpoint), (args.upper, args.upper_checkpoint)):
        opened = [line.split("open_checkpoint ", 1)[1].strip() for line in (run / "vivado.log").read_text().splitlines()
                  if line.startswith("Command: open_checkpoint ")]
        if len(opened) != 1 or Path(opened[0]).resolve() != checkpoint.resolve():
            raise ValueError(f"{checkpoint} is not the checkpoint opened by the Vivado run in {run}")
    all_positions = set()
    for name, observed in upper.items():
        predicted = {}
        for key, value in lower[name].items():
            address, word, bit = coordinate(key)
            predicted[position((f"{int(address, 16) - 0x400000:08x}", word, bit))] = value
        if plan["upper_predicted_signed_deltas"][name] != predicted or observed != predicted:
            raise ValueError(f"The upper MMCM did not match its complete signed prediction for {name}")
        all_positions.update(coordinate(key) for key in observed)
    for name, profile in lower.items():
        all_positions.update(coordinate(key) for key in profile)
    periods = sorted({int(name.split("_")[1]) for name in lower if name != "base"})
    held_out = sorted({int(name.split("_")[1]) for name in upper if name != "base"})
    return {**TOOL, "status": "controlled-mmcm-spread-period-transferred", "positions": len(all_positions),
            "scope": ("Fixed 1 GHz VCO, LOW bandwidth, SS_EN TRUE, CENTER_HIGH and DOWN_HIGH modes. Signed changes "
                      "are relative to CENTER_HIGH with the default modulation period on the same MMCM"),
            "modes": ["CENTER_HIGH", "DOWN_HIGH"], "measured_periods": periods, "held_out_upper_periods": held_out,
            "source_site": "MMCME2_ADV_X1Y0", "held_out_site": "MMCME2_ADV_X1Y1",
            "lower_controls_sha256": digest(args.lower / "controls.tsv"),
            "upper_controls_sha256": digest(args.upper / "controls.tsv"),
            "predictions_sha256": digest(args.predictions),
            "lower_checkpoint_sha256": digest(args.lower_checkpoint),
            "upper_checkpoint_sha256": digest(args.upper_checkpoint),
            "controlled_frame_masks": compact_masks(all_positions),
            "lower_signed_deltas": lower, "upper_signed_deltas": upper,
            "bitstreams_sha256": {f"{region}/{name}": digest(run / f"{name}.bit")
                                  for region, run, table in (("lower", args.lower, lower), ("upper", args.upper, upper))
                                  for name in table}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("lower", "upper", "lower_checkpoint", "upper_checkpoint", "predictions"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--period-transfer", action="store_true",
                        help="verify the sealed upper-region transfer of the lower modulation period sweep")
    args = parser.parse_args()
    part = xc7target.database(args.openxc7) / PART / "part.yaml"

    def read(path):
        return read_stream(args.openxc7, part, path)

    if args.period_transfer:
        print(json_text(verify_period_transfer(args, read)), end="")
        return

    lower, upper = (profiles(run, read) for run in (args.lower, args.upper))
    if (args.lower / "controls.tsv").read_bytes() != (args.upper / "controls.tsv").read_bytes():
        raise ValueError("The two MMCM regions must use the same effective spread-spectrum settings")
    plan = json.loads(args.predictions.read_text())
    all_positions = set()
    for name in CONTROLS:
        predicted = {}
        for key, value in lower[name]["signed_delta"].items():
            address, word, bit = coordinate(key)
            predicted[position((f"{int(address, 16) - 0x400000:08x}", word, bit))] = value
        if plan["part"] != PART or plan["signed_deltas"][name] != predicted or upper[name]["signed_delta"] != predicted:
            raise ValueError(f"The upper MMCM did not match its complete signed prediction for {name}")
        for region in (lower, upper):
            all_positions.update(coordinate(key) for key in region[name]["signed_delta"])
    data = {**TOOL, "status": "controlled-mmcm-spread-spectrum-transferred", "positions": len(all_positions),
            "scope": "Fixed 1 GHz VCO, LOW bandwidth, all four requested spread modes, one alternate 20 us modulation period and fine phase interaction",
            "controls_sha256": digest(args.lower / "controls.tsv"), "predictions_sha256": digest(args.predictions),
            "lower_checkpoint_sha256": digest(args.lower_checkpoint), "upper_checkpoint_sha256": digest(args.upper_checkpoint),
            "controlled_frame_masks": compact_masks(all_positions), "lower": lower, "upper": upper}
    print(json_text(data), end="")


if __name__ == "__main__":
    main()
