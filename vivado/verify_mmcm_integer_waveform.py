#!/usr/bin/env python3
"""Predict and verify integer MMCM phase and duty on a fixed Basys 3 fixture."""

import argparse
import csv
from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_UP
import json
from pathlib import Path
import re

from prjxray.db import Database
from prjxray.grid_types import BlockType

from lut_bank import PART, digest
from slicem_wide_ram import TOOL, checked_bits, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_mmcm_divider import open_source
from verify_mmcm_fractional_power import open_constraints
from verify_ram_reference import compact_masks
import xc7target


REVISION = "a90f27c1caefee5276f47440f4c730b50519a86f"
TILES = ("CMT_TOP_L_LOWER_B_X106Y9", "CMT_TOP_L_LOWER_B_X106Y61")
DIVIDERS = {"CLKFBOUT": 10, "CLKOUT0": 10, "CLKOUT1": 20, "CLKOUT2": 25, "CLKOUT3": 40}
MIRRORS = {"CLKOUT0": "CLKOUT5", "CLKFBOUT": "CLKOUT6"}
POWER = "POWER_REG_POWER_REG_POWER_REG"
CONTROL_GROUPS = {
    "phase": {
        "phase1_neg": "CLKOUT1_PHASE -45.0", "phase3_neg": "CLKOUT3_PHASE -22.5",
        "phase3_neg_quarter": "CLKOUT3_PHASE -90.0",
        "phase_mixed": "CLKOUT1_PHASE -45.0 CLKOUT2_PHASE 45.0 CLKOUT3_PHASE -22.5",
        "phase2_one": "CLKOUT2_PHASE 1.8", "phase2_two": "CLKOUT2_PHASE 3.6",
        "phase2_three": "CLKOUT2_PHASE 5.4", "phase2_four": "CLKOUT2_PHASE 7.2",
        "phase2_six": "CLKOUT2_PHASE 10.8", "phase3_neg_five": "CLKOUT3_PHASE -3.375",
        "phase_half_mixed": "CLKOUT1_PHASE -45.0 CLKOUT2_PHASE 7.2 CLKOUT3_PHASE -22.5",
    },
    "shared": {
        "output0_one": "CLKOUT0_PHASE 4.5", "output0_whole": "CLKOUT0_PHASE 36.0",
        "feedback_five": "CLKFBOUT_PHASE 22.5", "feedback_whole": "CLKFBOUT_PHASE 36.0",
        "phase_memory": "CLKOUT0_PHASE 13.5 CLKFBOUT_PHASE 27.0",
    },
    "duty": {
        "duty1_31": "CLKOUT1_DUTY_CYCLE 0.31", "duty1_325": "CLKOUT1_DUTY_CYCLE 0.325",
        "duty1_338": "CLKOUT1_DUTY_CYCLE 0.338", "duty1_367": "CLKOUT1_DUTY_CYCLE 0.367",
        "duty1_short": "CLKOUT1_DUTY_CYCLE 0.035", "duty1_long": "CLKOUT1_DUTY_CYCLE 0.975",
        "duty2_40": "CLKOUT2_DUTY_CYCLE 0.4", "duty2_425": "CLKOUT2_DUTY_CYCLE 0.425",
        "duty3_365": "CLKOUT3_DUTY_CYCLE 0.365",
        "duty_mixed": "CLKOUT1_DUTY_CYCLE 0.338 CLKOUT2_DUTY_CYCLE 0.425 CLKOUT3_DUTY_CYCLE 0.365",
    },
}
LOWER = {"base": "", **{case: setting for group in CONTROL_GROUPS.values() for case, setting in group.items()}}
UPPER = {case: LOWER[case] for case in ("base", "phase_mixed", "feedback_five", "output0_one", "duty_mixed",
                                      "duty1_short")}
OPEN_CASES = ("base", "phase_mixed", "phase_memory", "duty_mixed", "duty1_short")


def settings(statement):
    words = statement.split()
    return dict(zip(words[::2], words[1::2], strict=True))


def registers(values):
    result = {}
    phase_power = False
    for output, divider in DIVIDERS.items():
        phase = Decimal(values.get(f"{output}_PHASE", "0"))
        if phase < 0:
            phase -= 360 * (phase / 360).to_integral_value(rounding=ROUND_FLOOR)
        steps = int((phase * divider / 45).to_integral_value(rounding=ROUND_FLOOR))
        delay, mux = divmod(steps, 8)
        result[f"{output}_CLKOUT1_PHASE_MUX"] = (mux, 3)
        result[f"{output}_CLKOUT2_DELAY_TIME"] = (delay, 6)
        if output in MIRRORS:
            result[f"{MIRRORS[output]}_CLKOUT2_FRACTIONAL_PHASE_MUX_F"] = (mux, 3)
        phase_power |= mux % 4 != 0
        if output == "CLKFBOUT":
            continue
        duty = Decimal(values.get(f"{output}_DUTY_CYCLE", "0.5"))
        half_cycles = int((2 * divider * duty).to_integral_value(rounding=ROUND_HALF_UP))
        high, edge = divmod(max(2, min(half_cycles, 2 * divider - 1)), 2)
        result[f"{output}_CLKOUT1_HIGH_TIME"] = (high, 6)
        result[f"{output}_CLKOUT1_LOW_TIME"] = (divider - high, 6)
        result[f"{output}_CLKOUT2_EDGE"] = (edge, 1)
    result[POWER] = (0x9900 if phase_power else 0x0100, 16)
    return result


def fields(grid, tile, values):
    info = grid.gridinfo_at_tilename(tile)
    mapper = grid.get_tile_segbits_at_tilename(tile)
    output = {}
    for name, (value, width) in registers(values).items():
        feature = f"{info.tile_type}.MMCME2_ADV.{name}"
        for index in range(width):
            (_, bit), = mapper.feature_to_bits(info.bits, feature, index)
            coord = f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32
            if coord in output:
                raise ValueError(f"Overlapping phase or duty fields at {coord}")
            output[coord] = int(bool(value & (1 << index)) == bit.isset)
    return output


def fixture(region):
    source = Path(__file__).with_name("mmcm_controls_probe.v").read_text()
    if region == 1:
        source = source.replace("wire feedback, locked;", "wire feedback, locked, buffered_input;\n"
                                "    BUFG clock_entry (.I(clk), .O(buffered_input));")
        source = source.replace(".CLKIN1(clk)", ".CLKIN1(buffered_input)").replace("MMCME2_ADV_X1Y0", "MMCME2_ADV_X1Y1")
    return source


def open_fixture(case):
    source = open_source(DIVIDERS["CLKOUT1"])
    values = settings(LOWER[case])
    if case == "phase_memory":
        controls = ", ".join(f".{parameter}({value})" for parameter, value in values.items())
        return source.replace('.COMPENSATION("INTERNAL")', f'{controls}, .COMPENSATION("INTERNAL")')
    for parameter, value in values.items():
        clock = parameter.removesuffix("_PHASE").removesuffix("_DUTY_CYCLE")
        source, count = re.subn(rf"\.{clock}_DIVIDE(?:_F)?\([0-9.]+\)",
                                lambda match: f"{match[0]}, .{parameter}({value})", source)
        if count != 1:
            raise ValueError(f"The open fixture is missing the divider for {parameter}")
    return source


def encoded_payload(build):
    for payload in sorted(build.glob("encoder.*/project.bin")):
        if (payload.parent / "artifacts.sha256").is_file() and digest(payload) == digest(payload.with_name("reference.bin")):
            return digest(payload)
    raise ValueError(f"Missing byte-exact Rust assembly in {build}")


def verify_assembly(args, part, grid):
    if set(args.build) != set(OPEN_CASES):
        raise ValueError("Supply each open assembly case exactly once")
    native_path = args.run / "verification.json"
    native = json.loads(native_path.read_text())
    tile = TILES[0]
    if native["status"] != "controlled-mmcm-integer-waveforms-verified" or native["tile"] != tile:
        raise ValueError("Expected the verified lower MMCM matrix")
    window = grid.gridinfo_at_tilename(tile).bits[BlockType.CLB_IO_CLK]
    baseline = read_stream(args.openxc7, part, args.build["base"] / "design.bit")
    if (args.build["base"] / "design.frames").read_bytes() != (args.stock_base / "design.frames").read_bytes():
        raise ValueError("The patched baseline frames differ from stock nextpnr")
    records = {}
    for case, build in args.build.items():
        if ((build / "source.v").read_text() != open_fixture(case)
                or (build / "constraints.xdc").read_text() != open_constraints()):
            raise ValueError(f"Open fixture source or constraints differ in {case}")
        module, = json.loads((build / "routed.json").read_text())["modules"].values()
        if module["cells"]["clocks"]["attributes"]["NEXTPNR_BEL"] != "MMCME2_ADV_X1Y0/MMCME2_ADV":
            raise ValueError(f"The lower MMCM moved in {case}")
        native_stream = args.run / f"{case}.bit"
        if digest(native_stream) != native["cases"][case]["bitstream_sha256"]:
            raise ValueError(f"The native bitstream changed in {case}")
        open_stream = build / "design.bit"
        observed = read_stream(args.openxc7, part, open_stream)
        checked_bits(observed, fields(grid, tile, settings(LOWER[case])), f"Open waveform fields in {case}")
        delta = changes(baseline, observed)
        scoped = {coord: value for coord, value in delta.items()
                  if window.base_address <= int(coord[0], 16) < window.base_address + window.frames
                  and window.offset <= coord[1] < window.offset + window.words}
        expected = native["cases"][case]["signed_frame_delta"]
        if to_absolute(scoped) != expected:
            raise ValueError(f"The open CMT delta differs from the complete native frame delta in {case}")
        records[case] = {"scoped_signed_delta": expected, "changes_outside_cmt": len(delta) - len(scoped),
                         "native_bitstream_sha256": digest(native_stream), "open_bitstream_sha256": digest(open_stream),
                         "rust_payload_sha256": encoded_payload(build), "routed_sha256": digest(build / "routed.json")}
    return {**TOOL, "status": "exact-cmt-field-deltas-and-rust-payloads", "tile": tile, "cases": records,
            "native_verification_sha256": digest(native_path), "stock_baseline_frames_sha256": digest(args.stock_base / "design.frames"),
            "nextpnr_patch_sha256": digest(Path(__file__).parents[1] / "openxc7/nextpnr-xilinx-mmcm-integer-waveforms.patch")}


def predict(grid, tile, controls):
    baseline = fields(grid, tile, {})
    return {name: to_absolute({coord: bit for coord, bit in fields(grid, tile, settings(statement)).items()
                              if bit != baseline[coord]}) for name, statement in controls.items()}


def verify(run, toolchain, part, grid, tile, controls, expected):
    with (run / "settings.tsv").open() as stream:
        actual_settings = [(row["case"], row["settings"], row["status"])
                           for row in csv.DictReader(stream, delimiter="\t")]
    if actual_settings != [(name, statement, "generated") for name, statement in controls.items()]:
        raise ValueError("The native MMCM settings differ from the control matrix")
    base = read_stream(toolchain, part, run / "base.bit")
    baseline = fields(grid, tile, {})
    if any((coord in base) != value for coord, value in baseline.items()):
        raise ValueError("The native baseline fields disagree with the integer waveform model")
    measurements = {}
    for case in controls:
        path = run / f"{case}.bit"
        actual = to_absolute(changes(base, read_stream(toolchain, part, path)))
        if actual != expected[case]:
            missing = {coord: value for coord, value in expected[case].items() if actual.get(coord) != value}
            extra = {coord: value for coord, value in actual.items() if expected[case].get(coord) != value}
            raise ValueError(f"{tile}/{case} has unmatched frame changes, expected {missing}, observed {extra}")
        measurements[case] = {"settings": settings(controls[case]), "bitstream_sha256": digest(path),
                              "signed_frame_delta": actual}
    changed = {coord for name, statement in controls.items() for coord, bit in fields(grid, tile, settings(statement)).items()
               if bit != baseline[coord]}
    return {**TOOL, "status": "controlled-mmcm-integer-waveforms-verified", "tile": tile,
            "verification": "exact-decoded-frame-data-match",
            "prjxray_db": REVISION, "cases": measurements, "part_yaml_sha256": digest(part),
            "driver_sha256": digest(Path(__file__)), "fixture_sha256": digest(run / "probe.v"),
            "prediction_sha256": digest(run / "predictions.json"), "positions": len(changed),
            "controlled_frame_masks": compact_masks(changed)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "verify", "prepare-open", "verify-open"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--region", type=int, choices=(0, 1), default=0)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--build", nargs=2, action="append", default=[], metavar=("CASE", "BUILD"))
    parser.add_argument("--stock-base", type=Path)
    args = parser.parse_args()
    if args.phase == "prepare-open":
        args.run.mkdir(parents=True, exist_ok=True)
        (args.run / "pins.xdc").write_text(open_constraints())
        for case in OPEN_CASES:
            (args.run / f"{case}.v").write_text(open_fixture(case))
        return
    database = xc7target.database(args.openxc7)
    part = database / PART / "part.yaml"
    grid = Database(database, PART).grid()
    if args.phase == "verify-open":
        if not args.stock_base or len(args.build) != len(OPEN_CASES):
            parser.error("verify-open requires a stock baseline and all open assembly cases")
        args.build = {case: Path(build) for case, build in args.build}
        print(json_text(verify_assembly(args, part, grid)), end="")
        return
    controls = (LOWER, UPPER)[args.region]
    tile = TILES[args.region]
    expected = predict(grid, tile, controls)
    prediction_file = args.run / "predictions.json"
    if args.phase == "prepare":
        args.run.mkdir(parents=True, exist_ok=True)
        (args.run / "probe.v").write_text(fixture(args.region))
        (args.run / "controls.tsv").write_text("".join(f"{case}\t{statement}\n" for case, statement in controls.items()))
        prediction_file.write_text(json_text(expected))
    else:
        if json.loads(prediction_file.read_text()) != expected:
            raise ValueError("The sealed predictions differ from the waveform model")
        result = verify(args.run, args.openxc7, part, grid, tile, controls, expected)
        print(json_text(result), end="")


if __name__ == "__main__":
    main()
