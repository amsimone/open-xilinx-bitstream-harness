#!/usr/bin/env python3
"""Characterize the CMT power register used by fractional MMCM counters."""

import argparse
import csv
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import coordinate, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, checked_bits, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_mmcm_divider import CLOCK_SITE, TILE, open_source
from verify_ram_reference import compact_masks
import xc7target


POWER = "MMCME2_ADV.POWER_REG_POWER_REG_POWER_REG"
BLOCK = BlockType.CLB_IO_CLK
SETTINGS = {
    "base": "", "out125": "CLKOUT0_DIVIDE_F 10.125", "out375": "CLKOUT0_DIVIDE_F 11.375",
    "out750": "CLKOUT0_DIVIDE_F 17.750", "fb125": "CLKFBOUT_MULT_F 10.125", "fb625": "CLKFBOUT_MULT_F 10.625",
    "both": "CLKOUT0_DIVIDE_F 11.500 CLKFBOUT_MULT_F 10.625",
    "fractional_wide": "CLKOUT0_DIVIDE_F 13.250 BANDWIDTH HIGH", "integer11": "CLKOUT0_DIVIDE_F 11.000",
}


def matrix_text():
    return "".join(f"{case}\t{statement}\n" for case, statement in SETTINGS.items())


def power_positions(grid):
    info = grid.gridinfo_at_tilename(TILE)
    mapper = grid.get_tile_segbits_at_tilename(TILE)
    result = []
    for index in range(16):
        (_, field), = mapper.feature_to_bits(info.bits, f"{info.tile_type}.{POWER}", index)
        if not field.isset:
            raise ValueError("Expected a noninverted power-register field")
        result.append((f"{field.word_column:08x}", field.word_bit // 32, field.word_bit % 32))
    return result


def power_fields(positions, value):
    return {coord: value >> index & 1 for index, coord in enumerate(positions)}


def open_fixture(case):
    source = open_source(20)
    fields = SETTINGS[case].split()
    for name, value in zip(fields[::2], fields[1::2], strict=True):
        if name == "BANDWIDTH":
            source = source.replace('.COMPENSATION("INTERNAL")', f'.COMPENSATION("INTERNAL"), .BANDWIDTH("{value}")')
        else:
            source = source.replace(f".{name}(10.0)", f".{name}({value})")
    return source


def open_constraints():
    return (Path(__file__).with_name("basys3.xdc").read_text()
            + f"set_property BEL {CLOCK_SITE}/MMCME2_ADV [get_cells clocks]\n")


def verify_open(args, part, grid):
    record_path = args.run / "verification.json"
    record = json.loads(record_path.read_text())
    reference = args.run / f"{args.case}.bit"
    if (record["status"] != "controlled-mmcm-fractional-power-verified"
            or record["verified_bitstreams_sha256"][args.case] != digest(reference)
            or (args.build / "source.v").read_text() != open_fixture(args.case)
            or (args.build / "constraints.xdc").read_text() != open_constraints()):
        raise ValueError("The fractional open build or Vivado reference differs from the experiment")
    module, = json.loads((args.build / "routed.json").read_text())["modules"].values()
    if module["cells"]["clocks"]["attributes"]["NEXTPNR_BEL"] != f"{CLOCK_SITE}/MMCME2_ADV":
        raise ValueError("The fractional open build used a different MMCM site")
    stream = args.build / "design.bit"
    native = read_stream(args.openxc7, part, reference)
    opened = read_stream(args.openxc7, part, stream)
    power = {coordinate(coord): value for coord, value in record["expected_power_register_fields"][args.case].items()}
    checked_bits(native, power, "Vivado power register")
    checked_bits(opened, power, "OpenXC7 power register")
    if args.before is not None:
        actual = changes(read_stream(args.openxc7, part, args.before), opened)
        power_bits = power_positions(grid)
        correction = {power_bits[index]: 1 for index in record["fractional_power_bits"]}
        if actual != correction:
            raise ValueError("The complete open bitstream change differs from the verified power correction")
    if args.integer_build is not None:
        window = grid.gridinfo_at_tilename(TILE).bits[BLOCK]
        native_base = read_stream(args.openxc7, part, args.run / "base.bit")
        open_base = read_stream(args.openxc7, part, args.integer_build / "design.bit")
        mmcm = {coord: value for coord, value in changes(open_base, opened).items()
                if window.base_address <= int(coord[0], 16) < window.base_address + window.frames
                and window.offset <= coord[1] < window.offset + window.words}
        if mmcm != changes(native_base, native):
            raise ValueError("The complete CMT tile frame change differs from Vivado")
    for encoder in args.build.glob("encoder.*/project.bin"):
        if (encoder.parent / "artifacts.sha256").is_file() and digest(encoder) == digest(encoder.with_name("reference.bin")):
            break
    else:
        raise ValueError("Missing the verified Rust payload for the fractional build")
    result = {**TOOL, "status": "absolute-mmcm-fractional-power-fields-match", "hardware": "pending", "case": args.case,
              "model_sha256": digest(record_path), "vivado_bitstream_sha256": digest(reference),
              "open_bitstream_sha256": digest(stream), "absolute_power_register": to_absolute(power),
              "project_encoder_payload_sha256": digest(encoder), "feature_ledger_sha256": digest(args.build / "feature-ledger.tsv"),
              "source_sha256": digest(args.build / "source.v"), "positions_checked": len(power)}
    if args.before is not None:
        result["uncorrected_open_bitstream_sha256"] = digest(args.before)
        result["whole_open_frame_changes"] = to_absolute(correction)
    if args.integer_build is not None:
        result["complete_cmt_frame_changes"] = to_absolute(mmcm)
    print(json_text(result), end="")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "predict", "verify", "prepare-open", "verify-open"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--calibration", type=Path)
    parser.add_argument("--case", choices=SETTINGS)
    parser.add_argument("--build", type=Path)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--integer-build", type=Path, help="enable the complete CMT tile delta comparison")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if args.phase == "prepare":
        args.run.mkdir()
        (args.run / "controls.tsv").write_text(matrix_text())
        return
    if args.phase == "prepare-open":
        if args.case is None:
            parser.error("prepare-open requires --case")
        args.run.mkdir()
        (args.run / "probe.v").write_text(open_fixture(args.case))
        (args.run / "pins.xdc").write_text(open_constraints())
        return
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    grid = Database(str(root), PART).grid()
    if args.phase == "verify-open":
        if args.build is None or args.case is None:
            parser.error("verify-open requires --build and --case")
        verify_open(args, part, grid)
        return
    if args.calibration is None:
        parser.error("The native prediction requires the original MMCM --calibration")
    table = args.run / "controls.tsv"
    if table.read_text() != matrix_text():
        raise ValueError("The prospective fractional MMCM matrix changed")
    positions = power_positions(grid)
    paths = {case: args.calibration / f"{case}.bit" for case in ("base", "fractional0")}
    images = {name: read_stream(args.openxc7, part, path) for name, path in paths.items()}
    baseline = sum(1 << index for index, coord in enumerate(positions) if coord in images["base"])
    fractional = sum(1 << index for index, coord in enumerate(positions) if coord in images["fractional0"])
    if (baseline, fractional) != (0x0100, 0x9900):
        raise ValueError("The integer and fractional calibration registers changed")
    values = {case: power_fields(positions, baseline if case in {"base", "integer11"} else fractional) for case in SETTINGS}
    plan = {"part": PART, "tile": TILE, "checkpoint_sha256": digest(args.calibration / "reference.dcp"),
            "settings_sha256": digest(table), "calibration_bitstreams_sha256": {k: digest(v) for k, v in paths.items()},
            "expected_power_register_fields": {case: to_absolute(bits) for case, bits in values.items()}}
    prediction = args.run / "predictions.json"
    if args.phase == "predict":
        with prediction.open("x") as output:
            output.write(json_text(plan))
        return
    if plan != json.loads(prediction.read_text()):
        raise ValueError("The saved fractional power predictions changed")
    with (args.run / "settings.tsv").open() as source:
        results = list(csv.DictReader(source, delimiter="\t"))
    if [(r["case"], r["settings"]) for r in results] != list(SETTINGS.items()):
        raise ValueError("The effective fractional matrix differs")
    verified, rejected = {}, []
    for case in results:
        label = case["case"]
        if case["status"] == "rejected":
            rejected.append(label)
            continue
        if case["status"] != "generated":
            raise ValueError(f"Unexpected outcome in {label}")
        stream = args.run / f"{label}.bit"
        checked_bits(read_stream(args.openxc7, part, stream), values[label], label)
        verified[label] = digest(stream)
    if not {"base", "integer11", "out125", "out375", "out750"} <= verified.keys():
        raise ValueError("Missing the required output-divider and integer power controls")
    correction = [index for index in range(16) if (baseline ^ fractional) & (1 << index)]
    if not {"fb125", "fb625", "both"} <= verified.keys():
        raise ValueError("Missing the required fractional feedback controls")
    record = {**TOOL, **plan, "status": "controlled-mmcm-fractional-power-verified", "site": CLOCK_SITE,
              "integer_power_register": f"{baseline:04x}", "fractional_power_register": f"{fractional:04x}",
              "fractional_power_bits": correction, "positions": len(correction),
              "controlled_frame_masks": compact_masks(positions[index] for index in correction),
              "prediction_sha256": digest(prediction), "part_yaml_sha256": digest(part),
              "reference_route_counts": route_counts(args.calibration / "route-status.rpt"),
              "verified_bitstreams_sha256": verified, "rejected_controls": rejected}
    (args.run / "verification.json").write_text(json_text(record))
    print(f"Verified the power register in {len(verified)} pinned Vivado cases")


if __name__ == "__main__":
    main()
