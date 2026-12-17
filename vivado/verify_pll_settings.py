#!/usr/bin/env python3
"""Predict and verify fixed-route PLLE2_ADV settings across clock regions."""

import argparse
import csv
from functools import partial
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import coordinate, position, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


SETTINGS = {
    "base": "",
    "rst_inv": "IS_RST_INVERTED 1'b1",
    "powerdown_inv": "IS_PWRDWN_INVERTED 1'b1",
    "input_select_inv": "IS_CLKINSEL_INVERTED 1'b1",
    "startup_wait": "STARTUP_WAIT TRUE",
    "bandwidth_low": "BANDWIDTH LOW",
    "bandwidth_high": "BANDWIDTH HIGH",
    "clkout0_divide7": "CLKOUT0_DIVIDE 7",
    "clkout0_divide16": "CLKOUT0_DIVIDE 16",
    "clkout0_phase90": "CLKOUT0_PHASE 90.0",
    "clkout0_duty30": "CLKOUT0_DUTY_CYCLE 0.300",
    "clkout1_divide17": "CLKOUT1_DIVIDE 17",
    "multiplier9": "CLKFBOUT_MULT 9",
    "multiplier11": "CLKFBOUT_MULT 11",
    "mixed": "IS_RST_INVERTED 1'b1 IS_PWRDWN_INVERTED 1'b1 IS_CLKINSEL_INVERTED 1'b1 "
             "BANDWIDTH HIGH CLKOUT0_DIVIDE 16 CLKOUT1_DIVIDE 17",
}


def prepare(run):
    source = Path(__file__).with_name("pll_controls_probe.v").read_text()
    for region, label in enumerate(("lower", "upper")):
        directory = run / label
        directory.mkdir(parents=True)
        fixture = source
        if region == 1:
            fixture = fixture.replace("PLLE2_ADV_X1Y0", "PLLE2_ADV_X1Y1")
            fixture = fixture.replace("    wire feedback, locked;\n", """    wire feedback, locked, global_clock, regional_clock;
    BUFG input_buffer (.I(clk), .O(global_clock));
    (* LOC = "BUFHCE_X1Y12" *) BUFHCE regional_buffer (.I(global_clock), .CE(1'b1), .O(regional_clock));
""").replace(".CLKIN1(clk), .CLKIN2(clk)", ".CLKIN1(regional_clock), .CLKIN2(regional_clock)")
        (directory / "probe.v").write_text(fixture)
        with (directory / "controls.tsv").open("w") as stream:
            csv.writer(stream, delimiter="\t", lineterminator="\n").writerows(SETTINGS.items())


def pll_geometry(grid, site):
    (name,) = [tile for tile in grid.tiles() if site in grid.gridinfo_at_tilename(tile).sites]
    info = grid.gridinfo_at_tilename(name)
    return name, info.bits[BlockType.CLB_IO_CLK]


def measure(run, read):
    with (run / "controls.tsv").open() as stream:
        requested = list(csv.reader(stream, delimiter="\t"))
    with (run / "settings.tsv").open() as stream:
        effective = list(csv.DictReader(stream, delimiter="\t"))
    if (requested != [list(row) for row in SETTINGS.items()]
            or requested != [[row["case"], row["settings"]] for row in effective]
            or any(row["status"] != "generated" for row in effective)):
        raise ValueError(f"Unexpected or rejected PLL settings in {run}")
    baseline = read(run / "base.bit")
    if baseline != read(run / "reference.bit"):
        raise ValueError(f"The base PLL case changes the routed reference in {run}")
    cases = {}
    for row in effective:
        image = run / f"{row['case']}.bit"
        cases[row["case"]] = {"properties": row["settings"], "bitstream_sha256": digest(image),
                              "complete_signed_delta": to_absolute(changes(baseline, read(image)))}
    return {"source_sha256": digest(run / "probe.v"), "checkpoint_sha256": digest(run / "reference.dcp"),
            "controls_sha256": digest(run / "controls.tsv"), "route_counts": route_counts(run / "route-status.rpt"),
            "cases": cases}


def translate(lower, upper, signed):
    translated = {}
    for key, value in signed.items():
        frame, word, bit = coordinate(key)
        minor, offset = int(frame, 16) - lower.base_address, word - lower.offset
        if not 0 <= minor < min(lower.frames, upper.frames) or not 0 <= offset < min(lower.words, upper.words):
            raise ValueError(f"PLL case changed position {key} outside the shared tile layout")
        translated[position((f"{upper.base_address + minor:08x}", upper.offset + offset, bit))] = value
    return translated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", nargs="?", type=Path)
    parser.add_argument("predictions", nargs="?", type=Path)
    parser.add_argument("--prepare", type=Path)
    parser.add_argument("--predict", action="store_true")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if args.prepare:
        if args.run or args.predictions or args.predict:
            parser.error("--prepare requires only the new fixture directory")
        prepare(args.prepare)
        return
    if not args.run or not args.predictions:
        parser.error("supply the run directory and predictions path")
    database = xc7target.database(args.openxc7)
    grid = Database(database, PART).grid()
    read = partial(read_stream, args.openxc7, database / PART / "part.yaml")
    lower_tile, lower_window = pll_geometry(grid, "PLLE2_ADV_X1Y0")
    upper_tile, upper_window = pll_geometry(grid, "PLLE2_ADV_X1Y1")
    lower = measure(args.run / "lower", read)
    predicted = {label: translate(lower_window, upper_window, row["complete_signed_delta"])
                 for label, row in lower["cases"].items()}
    plan = {**TOOL, "lower_tile": lower_tile, "upper_tile": upper_tile, "lower": lower,
            "predicted_upper_signed_deltas": predicted}
    if args.predict:
        with args.predictions.open("x") as stream:
            stream.write(json_text(plan))
        return
    if plan != json.loads(args.predictions.read_text()):
        raise ValueError("The lower PLL cases disagree with the sealed predictions")
    upper = measure(args.run / "upper", read)
    if ({label: row["complete_signed_delta"] for label, row in upper["cases"].items()} != predicted
            or lower["controls_sha256"] != upper["controls_sha256"]
            or lower["source_sha256"] == upper["source_sha256"]):
        raise ValueError("The independent upper PLL cases disagree with the complete signed predictions")
    positions = {coordinate(key) for region in (lower, upper) for row in region["cases"].values()
                 for key in row["complete_signed_delta"]}
    result = {**plan, "status": "controlled-pll-settings-transferred", "upper": upper,
              "scope": "Selected legal PLLE2_ADV values with fixed placement and routing within each region",
              "predictions_sha256": digest(args.predictions), "positions": len(positions),
              "native_sweep_driver_sha256": digest(Path(__file__).with_name("mmcm_controls_sweep.tcl")),
              "controlled_frame_masks": compact_masks(positions), "verifier_sha256": digest(Path(__file__))}
    print(json_text(result), end="")


if __name__ == "__main__":
    main()
