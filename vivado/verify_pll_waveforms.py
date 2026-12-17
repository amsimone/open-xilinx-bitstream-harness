#!/usr/bin/env python3
"""Verify sealed OpenXC7 PLL counter predictions against two fixed native placements."""

import argparse
import csv
from functools import partial
from pathlib import Path
import json
import re

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import coordinate, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_pll_settings import pll_geometry, translate
from verify_ram_reference import compact_masks
import xc7target


WAVEFORMS = {
    "base": {},
    "unused2_shape": {"CLKOUT2_DIVIDE": 16, "CLKOUT2_DUTY_CYCLE": "0.344", "CLKOUT2_PHASE": "33.75"},
    "unused5_shape": {"CLKOUT5_DIVIDE": 64, "CLKOUT5_DUTY_CYCLE": "0.453", "CLKOUT5_PHASE": "-90.0"},
    "active0_half_edge": {"CLKOUT0_DIVIDE": 16, "CLKOUT0_DUTY_CYCLE": "0.344", "CLKOUT0_PHASE": "33.75"},
    "active1_negative_phase": {"CLKOUT1_DIVIDE": 12, "CLKOUT1_PHASE": "-90.0"},
    "mixed": {"STARTUP_WAIT": "TRUE", "CLKOUT3_DIVIDE": 16, "CLKOUT3_PHASE": "90.0", "CLKOUT0_DUTY_CYCLE": "0.300"},
}


def prepare(run):
    fixture = Path(__file__).with_name("pll_controls_probe.v").read_text()
    fixture = fixture.replace("    for (genvar index =", "    genvar index;\n    for (index =")
    run.mkdir(parents=True)
    for case, settings in WAVEFORMS.items():
        directory = run / case
        directory.mkdir()
        source = fixture
        for param, value in settings.items():
            literal = '\"TRUE\"' if value == "TRUE" else str(value)
            if f".{param}(" in source:
                source = re.sub(rf"\.{param}\([^)]*\)", f".{param}({literal})", source)
            else:
                source = source.replace(".BANDWIDTH", f".{param}({literal}), .BANDWIDTH", 1)
        (directory / "probe.v").write_text(source)
    for region in ("lower", "upper"):
        directory = run / region
        directory.mkdir()
        with (directory / "controls.tsv").open("w") as stream:
            writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
            writer.writerows((case, " ".join(f"{key} {value}" for key, value in settings.items()))
                             for case, settings in WAVEFORMS.items())


def mapped_positions(grid, tile, window):
    mapper = grid.get_tile_segbits_at_tilename(tile)
    positions = set()
    for name, assignments in mapper.segbits[BlockType.CLB_IO_CLK].items():
        if ".PLLE2_ADV." in name:
            for assignment in assignments:
                frame = window.base_address + assignment.word_column
                word = window.offset + assignment.word_bit // 32
                positions.add((f"{frame:08x}", word, assignment.word_bit % 32))
    return positions


def open_cases(run, baseline, read, positions, lower, upper):
    cases = {}
    for pointer in sorted(run.glob("*/path.txt")):
        label = pointer.parent.name
        build = Path(pointer.read_text().strip())
        image = build / "design.bit"
        local = {key: value for key, value in changes(baseline, read(image)).items() if key in positions}
        signed = to_absolute(local)
        cases[label] = {"lower": signed, "upper": translate(lower, upper, signed),
                        "open_bitstream_sha256": digest(image), "source_sha256": digest(build / "source.v"),
                        "open_fasm_sha256": digest(build / "design.fasm")}
    if not cases or cases["base"]["lower"]:
        raise ValueError("The open PLL baseline differs from its native reference")
    return cases


def native_cases(run, region, baseline, read, expected):
    with (run / "controls.tsv").open() as stream:
        requested = list(csv.reader(stream, delimiter="\t"))
    with (run / "settings.tsv").open() as stream:
        effective = list(csv.DictReader(stream, delimiter="\t"))
    if (requested != [[row["case"], row["settings"]] for row in effective]
            or any(row["status"] != "generated" for row in effective)
            or len(effective) != len(expected) or {row["case"] for row in effective} != expected.keys()):
        raise ValueError(f"Native PLL settings changed in {run}")
    results = {}
    for row in effective:
        label = row["case"]
        path = run / f"{label}.bit"
        actual = to_absolute(changes(baseline, read(path)))
        if actual != expected[label][region]:
            raise ValueError(f"{region} {label} differs from its complete signed frame prediction: {actual}")
        results[label] = {"properties": row["settings"], "complete_signed_delta": actual,
                          "bitstream_sha256": digest(path)}
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", nargs="?", type=Path)
    parser.add_argument("reference", nargs="?", type=Path)
    parser.add_argument("--prepare", type=Path)
    parser.add_argument("--predict", action="store_true")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if args.prepare:
        if args.run or args.reference or args.predict:
            parser.error("--prepare requires only the new fixture directory")
        prepare(args.prepare)
        return
    if not args.run or not args.reference:
        parser.error("supply the waveform run and existing native reference directories")
    database = xc7target.database(args.openxc7)
    grid = Database(database, PART).grid()
    read = partial(read_stream, args.openxc7, database / PART / "part.yaml")
    lower_tile, lower = pll_geometry(grid, "PLLE2_ADV_X1Y0")
    upper_tile, upper = pll_geometry(grid, "PLLE2_ADV_X1Y1")
    positions = mapped_positions(grid, lower_tile, lower)
    if len(positions) != 452:
        raise ValueError("The lower PLL candidate field scope changed")
    baseline = {region: read(args.reference / region / "base.bit") for region in ("lower", "upper")}
    cases = open_cases(args.run, baseline["lower"], read, positions, lower, upper)
    plan = {"part": PART, "lower_tile": lower_tile, "upper_tile": upper_tile, "cases": cases,
            "lower_checkpoint_sha256": digest(args.reference / "lower/reference.dcp"),
            "upper_checkpoint_sha256": digest(args.reference / "upper/reference.dcp"),
            "controls_sha256": digest(args.run / "upper/controls.tsv")}
    if digest(args.run / "lower/controls.tsv") != plan["controls_sha256"]:
        raise ValueError("Native controls differ between the two PLL placements")
    plan_path = args.run / "predictions.json"
    if args.predict:
        if any(path for region in ("lower", "upper") for path in (args.run / region).glob("*.bit")):
            raise ValueError("Seal the waveform predictions before generating the native images")
        with plan_path.open("x") as stream:
            stream.write(json_text(plan))
        return
    if plan != json.loads(plan_path.read_text()):
        raise ValueError("Open PLL prediction inputs differ from the sealed plan")
    measured = {region: {"cases": native_cases(args.run / region, region, baseline[region], read, cases),
                         "route_counts": route_counts(args.reference / region / "route-status.rpt")}
                for region in ("lower", "upper")}
    controlled = {coordinate(key) for region in measured.values() for row in region["cases"].values()
                  for key in row["complete_signed_delta"]}
    result = {**TOOL, **plan, **measured, "status": "controlled-pll-waveforms-predicted",
              "scope": "Complete native frame changes from open PLL waveform predictions at two fixed routed sites",
              "positions": len(controlled), "controlled_frame_masks": compact_masks(controlled),
              "native_driver_sha256": digest(Path(__file__).with_name("mmcm_controls_sweep.tcl")),
              "predictions_sha256": digest(plan_path), "verifier_sha256": digest(Path(__file__))}
    print(json_text(result), end="")


if __name__ == "__main__":
    main()
