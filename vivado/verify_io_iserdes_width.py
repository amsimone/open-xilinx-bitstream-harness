#!/usr/bin/env python3
"""Predict and verify single-site ISERDESE2 width settings at fixed pins."""

import argparse
import csv
import json
from pathlib import Path
import re

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import position, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, relative_fields, shared_fields, to_absolute, to_relative, translated
from verify_ram_reference import compact_masks


WIDTHS = {"DDR": (4, 6, 8), "SDR": tuple(range(2, 9))}
PIN_PAIRS = {"calibration": ("V16", "V17"), "transfer": ("U15", "U16")}
TILES = {"calibration": "LIOI3_X0Y11", "transfer": "LIOI3_X0Y3"}
CLOCK_TILE = "CMT_TOP_L_LOWER_B_X106Y9"
CLOCK_SITE = "MMCME2_ADV_X1Y0"
CASE_FIELDS = ("case", "width0", "rate0", "width1", "rate1", "divide")


def cases(rate):
    return [(f"{rate.lower()}{width}", str(width), rate, str(width), rate, str(width * (5 if rate == "DDR" else 10)))
            for width in WIDTHS[rate]]


def fixture(rate):
    directory = Path(__file__).resolve().parent
    source = (directory / "io_iserdes_probe.v").read_text()
    source = source.replace("assign led = ^captured;", "assign led = captured[0] ^ captured[4];")
    if rate == "SDR":
        source = source.replace('.DATA_RATE("DDR"), .DATA_WIDTH(4)', '.DATA_RATE("SDR"), .DATA_WIDTH(2)')
        source = source.replace(".CLKB(~clk_fast)", ".CLKB(1'b0)")
    calibration = (directory / "io_iserdes_pins.xdc").read_text()
    swaps = dict(zip((*PIN_PAIRS["calibration"], *PIN_PAIRS["transfer"]),
                     (*PIN_PAIRS["transfer"], *PIN_PAIRS["calibration"])))
    transfer = re.sub(r"\bPACKAGE_PIN (\w+)", lambda match: f"PACKAGE_PIN {swaps.get(match[1], match[1])}", calibration)
    transfer += f"set_property LOC {CLOCK_SITE} [get_cells clocks]\n"
    return source, {"calibration": calibration, "transfer": transfer}


def check_cases(run, rate):
    for name, tail in (("cases.tsv", ()), ("settings.tsv", ("result",))):
        with (run / name).open() as source:
            rows = [tuple(row) for row in csv.reader(source, delimiter="\t")]
        expected = [(*CASE_FIELDS, *tail), *(row + (("generated",) if tail else ()) for row in cases(rate))]
        if rows != expected:
            raise ValueError(f"Unexpected generated ISERDES settings in {run / name}")


def read_cases(run, openxc7, part, grid, tile, rate):
    check_cases(run, rate)
    info = grid.gridinfo_at_tilename(tile)
    mapper = grid.get_tile_segbits_at_tilename(tile)
    images, hashes = {}, {}
    for case, width, *_ in cases(rate):
        bitstream = run / f"{case}.bit"
        images[case] = image = read_stream(openxc7, part, bitstream)
        hashes[case] = digest(bitstream)
        for half in range(2):
            feature = f"{info.tile_type}.ILOGIC_Y{half}.ISERDES.NETWORKING.{rate}.W{width}"
            fields = list(mapper.feature_to_bits(info.bits, feature))
            if len(fields) != 15:
                raise ValueError(f"Expected 15 named width fields in {feature}")
            for _, assignment in fields:
                coord = f"{assignment.word_column:08x}", assignment.word_bit // 32, assignment.word_bit % 32
                if (coord in image) != assignment.isset:
                    raise ValueError(f"Project X-Ray differs for {case} at {tile}, ILOGIC_Y{half}, {position(coord)}")
    reference = run / "reference.bit"
    if read_stream(openxc7, part, reference) != next(iter(images.values())):
        raise ValueError(f"The baseline sweep changed frame data in {run}")
    return images, {"bitstreams_sha256": hashes, "route_counts": route_counts(run / "route-status.rpt"),
                    "checkpoint_sha256": digest(run / "reference.dcp"), "reference_sha256": digest(reference),
                    "effective_settings_sha256": digest(run / "settings.tsv"),
                    "sweep_driver_sha256": digest(run / "sweep-driver.tcl")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "predict", "verify"))
    parser.add_argument("rate", choices=WIDTHS)
    parser.add_argument("run", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    run, rate = args.run, args.rate
    source, constraints = fixture(rate)
    if args.phase == "prepare":
        driver = Path(__file__).with_name("io_iserdes_width_sweep.tcl").read_text()
        run.mkdir()
        for scope, pins in constraints.items():
            destination = run / scope
            destination.mkdir()
            (destination / "probe.v").write_text(source)
            (destination / "pins.xdc").write_text(pins)
            (destination / "sweep-driver.tcl").write_text(driver)
            with (destination / "cases.tsv").open("x", newline="") as output:
                csv.writer(output, delimiter="\t", lineterminator="\n").writerows([CASE_FIELDS, *cases(rate)])
        return

    for scope, pins in constraints.items():
        path = run / scope
        if (path / "probe.v").read_text() != source or (path / "pins.xdc").read_text() != pins:
            raise ValueError(f"Unexpected input fixture at {path}")
    db = args.openxc7 / "share/prjxray-db/artix7"
    part = db / PART / "part.yaml"
    grid = Database(str(db), PART).grid()
    windows = {scope: grid.gridinfo_at_tilename(tile).bits[BlockType.CLB_IO_CLK] for scope, tile in TILES.items()}
    clock = grid.gridinfo_at_tilename(CLOCK_TILE).bits[BlockType.CLB_IO_CLK]
    images, measurements = read_cases(run / "calibration", args.openxc7, part, grid, TILES["calibration"], rate)
    baseline = next(iter(images.values()))
    relative, clock_changes = {}, {}
    for case, image in images.items():
        delta = changes(baseline, image)
        if shared_fields(delta, [windows["calibration"], clock]):
            raise ValueError(f"Unexpected changes outside the input and clock sites in {case}")
        relative[case] = relative_fields(delta, windows["calibration"])
        clock_changes[case] = translated(relative_fields(delta, clock), clock)
    predictions = {case: translated(fields, windows["transfer"]) | clock_changes[case] for case, fields in relative.items()}
    manifest = {**TOOL, "scope": "Two-site transfer of single-site NETWORKING ISERDESE2 width in each ILOGIC half",
                "data_rate": rate, "legal_single_site_widths": list(WIDTHS[rate]), "pins_by_fixture": PIN_PAIRS,
                "tile_by_fixture": TILES, "clock_site": CLOCK_SITE, "part_yaml_sha256": digest(part),
                "source_sha256": digest(run / "calibration" / "probe.v"), "calibration": measurements,
                "case_matrix_sha256": digest(run / "calibration" / "cases.tsv"),
                "pins_sha256": {scope: digest(run / scope / "pins.xdc") for scope in TILES},
                "relative_io_changes": {case: to_relative(fields) for case, fields in relative.items()},
                "clock_changes": {case: to_absolute(fields) for case, fields in clock_changes.items()},
                "held_out_complete_frame_changes": {case: to_absolute(fields) for case, fields in predictions.items()}}
    plan = run / "predictions.json"
    if args.phase == "predict":
        with plan.open("x") as output:
            output.write(json_text(manifest))
        return
    if plan.read_text() != json_text(manifest):
        raise ValueError("Saved ISERDES width transfer predictions changed")
    images, measurements = read_cases(run / "transfer", args.openxc7, part, grid, TILES["transfer"], rate)
    baseline = next(iter(images.values()))
    for case, image in images.items():
        observed = changes(baseline, image)
        if observed != predictions[case]:
            raise ValueError(f"Complete frame difference for {case}: {to_absolute(observed)}; expected {to_absolute(predictions[case])}")
    local = set().union(*(fields.keys() for fields in relative.values()))
    positions = set().union(*(translated(dict.fromkeys(local, 1), window).keys() for window in windows.values()))
    record = {**manifest, "status": "controlled-iserdes-width-transferred", "verification": measurements,
              "prediction_sha256": digest(plan), "held_out_width_cases": len(images) - 1,
              "positions": len(positions), "controlled_frame_masks": compact_masks(dict.fromkeys(positions, 1))}
    (run / "verification.json").write_text(json_text(record))
    print(f"Verified {len(positions)} local {rate} width positions and {len(images) - 1} complete independent frame deltas")


if __name__ == "__main__":
    main()
