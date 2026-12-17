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
import xc7target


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


def open_fixture(rate, width, direct=False):
    source, constraints = fixture(rate)
    base_width = WIDTHS[rate][0]
    divide = width * (5 if rate == "DDR" else 10)
    source = source.replace(f".DATA_WIDTH({base_width})", f".DATA_WIDTH({width})")
    if direct:
        source = source.replace(".CLKOUT1_DIVIDE(20)", f".CLKOUT1_DIVIDE({divide})")
        for name in ("DDLY", "OFB", "CLKDIVP", "OCLK", "OCLKB", "SHIFTIN1", "SHIFTIN2"):
            source = re.sub(rf"\s*\.{name}\(1'b0\),", "", source)
        return source, constraints["calibration"]
    source = source.replace("wire [7:0] captured;", "wire [7:0] captured;\n    wire [1:0] delayed;\n    wire clk_ref_raw, clk_ref;")
    source = source.replace(".CLKOUT1_DIVIDE(20)", f".CLKOUT1_DIVIDE({divide}), .CLKOUT2_DIVIDE(5)")
    source = source.replace(".CLKOUT1(clk_div_raw)", ".CLKOUT1(clk_div_raw), .CLKOUT2(clk_ref_raw)")
    source = source.replace("    genvar index;", """    BUFG delay_clock (.I(clk_ref_raw), .O(clk_ref));
    (* IODELAY_GROUP = "capture_delay" *)
    IDELAYCTRL delay_control (.REFCLK(clk_ref), .RST(control));

    genvar index;""")
    source = source.replace('        (* DONT_TOUCH = "TRUE" *)\n        ISERDESE2', """        (* IODELAY_GROUP = "capture_delay", DONT_TOUCH = "TRUE" *)
        IDELAYE2 #(
            .DELAY_SRC("IDATAIN"), .IDELAY_TYPE("FIXED"), .REFCLK_FREQUENCY(200.0)
        ) input_delay (
            .IDATAIN(serial_data[index]), .DATAOUT(delayed[index]), .DATAIN(1'b0), .C(1'b0),
            .CE(1'b0), .INC(1'b0), .LD(1'b0), .LDPIPEEN(1'b0), .REGRST(1'b0),
            .CINVCTRL(1'b0), .CNTVALUEIN(5'b0)
        );
        (* DONT_TOUCH = "TRUE" *)
        ISERDESE2""")
    source = source.replace('.IOBDELAY("NONE")', '.IOBDELAY("IFD")')
    source = source.replace(".D(serial_data[index]), .DDLY(1'b0), .OFB(1'b0)", ".D(1'b0), .DDLY(delayed[index]), .OFB()")
    source = source.replace(".OCLK(1'b0), .OCLKB(1'b0)", ".OCLK(), .OCLKB()")
    return source, constraints["calibration"]


def check_cases(run, rate):
    for name, tail in (("cases.tsv", ()), ("settings.tsv", ("result",))):
        with (run / name).open() as source:
            rows = [tuple(row) for row in csv.reader(source, delimiter="\t")]
        expected = [(*CASE_FIELDS, *tail), *(row + (("generated",) if tail else ()) for row in cases(rate))]
        if rows != expected:
            raise ValueError(f"Unexpected generated ISERDES settings in {run / name}")


def width_fields(grid, tile, rate, width):
    info = grid.gridinfo_at_tilename(tile)
    mapper = grid.get_tile_segbits_at_tilename(tile)
    assignments = {}
    for half in range(2):
        feature = f"{info.tile_type}.ILOGIC_Y{half}.ISERDES.NETWORKING.{rate}.W{width}"
        fields = list(mapper.feature_to_bits(info.bits, feature))
        if len(fields) != 15:
            raise ValueError(f"Expected 15 named width fields in {feature}")
        for _, assignment in fields:
            coord = f"{assignment.word_column:08x}", assignment.word_bit // 32, assignment.word_bit % 32
            if coord in assignments:
                raise ValueError(f"The ILOGIC halves share an assignment at {position(coord)}")
            assignments[coord] = assignment.isset
    return assignments


def check_width(name, image, assignments):
    for coord, expected in assignments.items():
        if (coord in image) != expected:
            raise ValueError(f"The named ISERDES assignment differs in {name} at {position(coord)}")


def read_cases(run, openxc7, part, grid, tile, rate):
    check_cases(run, rate)
    images, hashes = {}, {}
    for case, width, *_ in cases(rate):
        bitstream = run / f"{case}.bit"
        images[case] = image = read_stream(openxc7, part, bitstream)
        hashes[case] = digest(bitstream)
        check_width(case, image, width_fields(grid, tile, rate, width))
    reference = run / "reference.bit"
    if read_stream(openxc7, part, reference) != next(iter(images.values())):
        raise ValueError(f"The baseline sweep changed frame data in {run}")
    return images, {"bitstreams_sha256": hashes, "route_counts": route_counts(run / "route-status.rpt"),
                    "checkpoint_sha256": digest(run / "reference.dcp"), "reference_sha256": digest(reference),
                    "effective_settings_sha256": digest(run / "settings.tsv"),
                    "sweep_driver_sha256": digest(run / "sweep-driver.tcl")}


def verify_open(run, build, openxc7, part, grid, rate, width, direct=False, field_report=None):
    source, constraints = open_fixture(rate, width, direct)
    if (build / "source.v").read_text() != source or (build / "constraints.xdc").read_text() != constraints:
        raise ValueError("The OpenXC7 build differs from the prepared input fixture")
    tile = TILES["calibration"]
    expected_sites = {name for name, kind in grid.gridinfo_at_tilename(tile).sites.items() if kind == "ILOGICE3"}
    module, = json.loads((build / "routed.json").read_text())["modules"].values()
    receivers = [cell for cell in module["cells"].values() if cell["type"] == "ISERDESE2_ISERDESE2"]
    sites = {cell["attributes"]["NEXTPNR_BEL"].split("/", 1)[0] for cell in receivers}
    delay_mode = "NONE" if direct else "IFD"
    if sites != expected_sites or len(receivers) != len(sites) or any(
        cell["parameters"]["DATA_RATE"] != rate or int(cell["parameters"]["DATA_WIDTH"], 2) != width
        or cell["parameters"]["IOBDELAY"] != delay_mode for cell in receivers
    ):
        raise ValueError("The build uses different serializer sites, width, or input delay settings")
    if direct:
        pads = {tuple(cell["connections"]["OUT"]) for cell in module["cells"].values()
                if cell["type"] in {"IOB33_INBUF_EN", "IOB33_INBUF_DCIEN"} and cell["connections"].get("OUT")}
        if any(tuple(cell["connections"]["D"]) not in pads or cell["connections"].get("DDLY") for cell in receivers):
            raise ValueError("The serializer data input is not wired directly to an input pad")
    name = f"{rate.lower()}{width}"
    reference = run / "calibration" / f"{name}.bit"
    verification = run / "verification.json"
    record = json.loads(verification.read_text())
    if (record["status"] != "controlled-iserdes-width-transferred" or record["data_rate"] != rate
            or record["calibration"]["bitstreams_sha256"][name] != digest(reference)):
        raise ValueError("Expected a verified Vivado input-width reference")
    bitstream = build / "design.bit"
    expected = width_fields(grid, tile, rate, width)
    if direct:
        info = grid.gridinfo_at_tilename(tile)
        mapper = grid.get_tile_segbits_at_tilename(tile)
        for half in range(2):
            for suffix, enabled in (("ZINV_D", True), ("IFFDELMUXE3.P0", False)):
                (_, bit), = mapper.feature_to_bits(info.bits, f"{info.tile_type}.ILOGIC_Y{half}.{suffix}")
                coord = f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32
                expected[coord] = enabled == bit.isset
    for path in (reference, bitstream):
        check_width(path, read_stream(openxc7, part, path), expected)
    for payload in build.glob("encoder.*/project.bin"):
        if (payload.parent / "artifacts.sha256").is_file() and digest(payload) == digest(payload.with_name("reference.bin")):
            break
    else:
        raise ValueError("Missing byte-exact Rust assembly for the input width build")
    input_connection = "IOB OUT to ISERDESE2 D" if direct else "IDELAYE2 DATAOUT to ISERDESE2 DDLY"
    result = {**TOOL, "status": "absolute-iserdes-width-fields-match", "data_rate": rate, "width": width,
              "input_connection": input_connection, "sites": sorted(sites),
              "positions_checked": len(expected), "configuration": to_absolute({coord: int(value) for coord, value in expected.items()}),
              "width_model_sha256": digest(verification), "vivado_bitstream_sha256": digest(reference),
              "open_bitstream_sha256": digest(bitstream), "project_encoder_payload_sha256": digest(payload),
              "routed_sha256": digest(build / "routed.json"), "feature_ledger_sha256": digest(build / "feature-ledger.tsv"),
              "source_sha256": digest(build / "source.v"), "constraints_sha256": digest(build / "constraints.xdc")}
    if field_report:
        fields = {
            **TOOL, "status": "vivado-field-matched",
            "scope": f"Two ISERDESE2 sites using {input_connection}, {rate}{width}",
            "bitstreams_sha256": {"vivado": digest(reference), "open": digest(bitstream)},
            "matched_positions": sorted(result["configuration"]),
            "matched_values": result["configuration"], "width_model_sha256": digest(verification),
        }
        with field_report.open("x") as output:
            output.write(json_text(fields))
    print(json_text(result), end="")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "predict", "verify", "prepare-open", "verify-open"))
    parser.add_argument("rate", choices=WIDTHS)
    parser.add_argument("run", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--width", type=int)
    parser.add_argument("--build", type=Path)
    parser.add_argument("--direct-input", action="store_true", help="use the IOB input directly at the ISERDESE2 D port")
    parser.add_argument("--field-report", type=Path, help="save the matched positions for the device coverage ledger")
    args = parser.parse_args()
    run, rate = args.run, args.rate
    if args.phase.endswith("-open") and args.width not in WIDTHS[rate]:
        parser.error("Open assembly requires a single-site width for the selected rate")
    if args.phase == "prepare-open":
        source, pins = open_fixture(rate, args.width, args.direct_input)
        run.mkdir()
        (run / "probe.v").write_text(source)
        (run / "pins.xdc").write_text(pins)
        return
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

    db = xc7target.database(args.openxc7)
    part = db / PART / "part.yaml"
    grid = Database(str(db), PART).grid()
    if args.phase == "verify-open":
        if args.build is None:
            parser.error("verify-open requires an OpenXC7 build directory")
        verify_open(run, args.build, args.openxc7, part, grid, rate, args.width, args.direct_input, args.field_report)
        return
    for scope, pins in constraints.items():
        path = run / scope
        if (path / "probe.v").read_text() != source or (path / "pins.xdc").read_text() != pins:
            raise ValueError(f"Unexpected input fixture at {path}")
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
