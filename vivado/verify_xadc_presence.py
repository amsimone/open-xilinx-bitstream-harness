#!/usr/bin/env python3
"""Verify the Basys 3 XADC presence bit against paired legal native images."""

import argparse
import json
from pathlib import Path

from prjxray.db import Database

from compare_fasm_replay import coordinate, position, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, checked_bits, json_text, read_stream
from verify_directed_routes import pip_assignment
from verify_imux_bank import changed_fields
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


PRESENCE = "0000091a_059_00"
DCLK_POLARITY = "0000091b_060_08"
GROUND_CLOCK = "INT_L_X18Y76/INT_L.FAN_BOUNCE5->>CLK_L1"


def prepare(run):
    for experiment, site, truth_table in (("pilot", "SLICE_X0Y3", 6), ("heldout", "SLICE_X8Y40", 9)):
        for variant in ("base", "present"):
            directory = run / experiment / variant
            directory.mkdir(parents=True)
            monitor = ('    (* DONT_TOUCH = "TRUE", LOC = "XADC_X0Y0" *) XADC #(.INIT_42(16\'h0000)) monitor ();\n'
                       if variant == "present" else "")
            source = (
                "module xadc_presence_probe(input wire clk, input wire switch0, input wire switch1, output wire led);\n"
                f'    (* DONT_TOUCH = "TRUE", LOC = "{site}", BEL = "A6LUT", LOCK_PINS = "I0:A1,I1:A2" *)\n'
                f"    LUT2 #(.INIT(4'h{truth_table:x})) output_lut (.I0(switch0), .I1(switch1), .O(led));\n"
                f"{monitor}endmodule\n"
            )
            (directory / "probe.v").write_text(source)


def derive(pilot, heldout, toolchain, part, grid):
    before, after = (set((pilot / label / "pips.tsv").read_text().splitlines()) for label in ("base", "present"))
    monitor = {pip for pip in after - before if pip.startswith("MONITOR_BOT_")}
    if before - after or len(monitor) != 4:
        raise ValueError("Expected four grounded monitor input connections and preservation of the existing routes")
    baseline = read_stream(toolchain, part, pilot / "base/reference.bit")
    surroundings, lut_routes = changed_fields(grid, baseline, before, after - monitor)
    if lut_routes:
        raise ValueError("Adding the idle XADC changed an unrelated LUT route")
    _, ground = pip_assignment(grid, GROUND_CLOCK)
    clock_sets = {position(key): 1 for key, value in ground.items() if value}
    clock_clears = sorted(position(key) for key, value in ground.items() if not value)
    local = {PRESENCE: 1, DCLK_POLARITY: 1}
    routing = {position(key): int(value) for key, value in surroundings.items()}
    return {
        "part": PART,
        "scope": "Unused XADC at XADC_X0Y0, explicitly zero INIT_42, independent surrounding logic",
        "diagnostic_pilot_images_sha256": {label: digest(pilot / label / "reference.bit") for label in ("base", "present")},
        "before_after_sources_sha256": {label: digest(heldout / label / "probe.v") for label in ("base", "present")},
        "surrounding_known_routing_set": routing,
        "monitor_site_pips": sorted(monitor),
        "implicit_ground_clock_candidate": {"tile": "INT_L_X18Y76", "feature": "INT_L.CLK_L1.FAN_BOUNCE5",
                                            "set": clock_sets, "clear_positions_before_and_after": clock_clears},
        "presence_candidate": {PRESENCE: 1},
        "known_dclk_polarity": {DCLK_POLARITY: 1},
        "complete_predicted_signed_delta": routing | clock_sets | local,
    }


def verify_pair(run, toolchain, part, grid, plan):
    base, present = (run / label for label in ("base", "present"))
    before_cells, after_cells = (set((case / "cells.tsv").read_text().splitlines()) for case in (base, present))
    if before_cells - after_cells or after_cells - before_cells != {
            "GND\t\t\tGND", "monitor\tXADC_X0Y0\tXADC.XADC\tXADC"}:
        raise ValueError(f"Unrelated placement changed in {run}")
    before, after = (set((case / "pips.tsv").read_text().splitlines()) for case in (base, present))
    monitor = {pip for pip in after - before if pip.startswith("MONITOR_BOT_")}
    if before - after or monitor != set(plan["monitor_site_pips"]):
        raise ValueError(f"The physical XADC connections differ in {run}")
    baseline, observed = (read_stream(toolchain, part, case / "reference.bit") for case in (base, present))
    surroundings, lut_routes = changed_fields(grid, baseline, before, after - monitor)
    if lut_routes or to_absolute(surroundings) != plan["surrounding_known_routing_set"]:
        raise ValueError(f"The surrounding switch assignments differ in {run}")
    _, ground = pip_assignment(grid, GROUND_CLOCK)
    if not ground:
        raise ValueError("Missing upstream assignments for the grounded clock selector")
    checked_bits(baseline, {key: False for key in ground}, "baseline ground clock")
    checked_bits(observed, ground, "present ground clock")
    ground_sets = {position(key): 1 for key, value in ground.items() if value}
    ground_clears = sorted(position(key) for key, value in ground.items() if not value)
    if (ground_sets != plan["implicit_ground_clock_candidate"]["set"]
            or ground_clears != plan["implicit_ground_clock_candidate"]["clear_positions_before_and_after"]):
        raise ValueError("The upstream clock selector differs from the sealed prediction")
    predicted = to_absolute(surroundings) | ground_sets | {PRESENCE: 1, DCLK_POLARITY: 1}
    if predicted != plan["complete_predicted_signed_delta"] or to_absolute(changes(baseline, observed)) != predicted:
        raise ValueError(f"The native XADC presence difference disagrees in {run}")
    return {
        label: {"source_sha256": digest(case / "probe.v"), "bitstream_sha256": digest(case / "reference.bit"),
                "checkpoint_sha256": digest(case / "reference.dcp"), "route_counts": route_counts(case / "route-status.rpt"),
                "placed_cells_sha256": digest(case / "cells.tsv"), "routed_pips_sha256": digest(case / "pips.tsv")}
        for label, case in (("base", base), ("present", present))
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("predictions", nargs="?", type=Path)
    parser.add_argument("pilot", nargs="?", type=Path)
    parser.add_argument("heldout", nargs="?", type=Path)
    parser.add_argument("--prepare", type=Path, help="generate the independent paired fixture sources")
    parser.add_argument("--predict", action="store_true", help="seal the pilot comparison before reading the held-out images")
    parser.add_argument("--active-bitstream", action="append", type=Path, default=[])
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if args.prepare:
        if any((args.predictions, args.pilot, args.heldout, args.active_bitstream, args.predict)):
            parser.error("--prepare requires only the new output directory")
        prepare(args.prepare)
        return
    if not all((args.predictions, args.pilot, args.heldout)):
        parser.error("supply the sealed predictions and both fixture directories")
    db = xc7target.database(args.openxc7)
    part = db / PART / "part.yaml"
    grid = Database(db, PART).grid()
    if args.predict:
        if args.active_bitstream:
            parser.error("supply active XADC images during verification")
        plan = derive(args.pilot, args.heldout, args.openxc7, part, grid)
        verify_pair(args.pilot, args.openxc7, part, grid, plan)
        with args.predictions.open("x") as stream:
            stream.write(json_text(plan))
        return
    plan = json.loads(args.predictions.read_text())
    if (plan["part"] != PART or plan["presence_candidate"] != {PRESENCE: 1}
            or plan["known_dclk_polarity"] != {DCLK_POLARITY: 1}):
        raise ValueError("Unexpected XADC presence prediction")
    pilot, heldout = (verify_pair(run, args.openxc7, part, grid, plan) for run in (args.pilot, args.heldout))
    if any(pilot[label]["bitstream_sha256"] != plan["diagnostic_pilot_images_sha256"][label]
           or heldout[label]["source_sha256"] != plan["before_after_sources_sha256"][label] for label in pilot):
        raise ValueError("The two pairs differ from the designated extraction and transfer designs")
    active = []
    for image in args.active_bitstream:
        checked_bits(read_stream(args.openxc7, part, image), {coordinate(PRESENCE): True}, str(image))
        active.append(digest(image))
    result = {**TOOL, "status": "controlled-xadc-presence-verified",
              "scope": "Two independent fabric designs with and without an idle XADC at XADC_X0Y0",
              "tile": "MONITOR_BOT_X46Y79", "feature": "MONITOR_BOT.XADC.IN_USE", "feature_token": "26_1888",
              "position": PRESENCE, "controlled_frame_masks": compact_masks([coordinate(PRESENCE)]),
              "predictions_sha256": digest(args.predictions), "pilot": pilot, "heldout": heldout,
              "additional_active_bitstreams_sha256": active, "signed_presence_delta": plan["complete_predicted_signed_delta"],
              "implicit_ground_clock": plan["implicit_ground_clock_candidate"], "verifier_sha256": digest(Path(__file__))}
    print(json_text(result), end="")


if __name__ == "__main__":
    main()
