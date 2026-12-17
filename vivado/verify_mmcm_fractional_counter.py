#!/usr/bin/env python3
"""Predict and verify fixed-route fractional MMCM register settings."""

import argparse
import csv
from decimal import Decimal
import json
from pathlib import Path
import sys

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import coordinate
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, checked_bits, json_text, read_stream
from verify_io_differential_slots import changes, local, to_absolute
from verify_mmcm_divider import CLOCK_SITE, TILE, open_source
from verify_mmcm_fractional_power import open_constraints, power_fields, power_positions
from verify_ram_reference import compact_masks

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "openxc7"))
from mmcm_fractional_counter_fasm import PARAMETERS, STATUS, counter_fields
import xc7target


RESIDUES = {f"out{whole}_{frac}": ("CLKOUT0", whole * 8 + frac) for whole in (10, 11) for frac in range(1, 8)}
TRANSFERS = {
    "even_other": ("CLKOUT0", 119), "odd_first": ("CLKOUT0", 121), "odd_high": ("CLKOUT0", 141),
    "lower": ("CLKOUT0", 29), "fb_odd_first": ("CLKFBOUT", 89), "fb_odd_middle": ("CLKFBOUT", 93),
    "fb_even_other": ("CLKFBOUT", 99), "lower_boundary": ("CLKOUT0", 17), "upper_boundary": ("CLKOUT0", 1023),
}
BATCHES = {"residues": RESIDUES, "transfer": TRANSFERS}
REJECTED = {"fb_even_other": "PDRC-34, 1237.500 MHz VCO at the fixed 100 MHz input"}


def setting(counter, eighths):
    return f"{PARAMETERS[counter][0]} {Decimal(eighths) / 8}"


def control_table(cases):
    return "base\t\n" + "".join(f"{case}\t{setting(*setting_pair)}\n" for case, setting_pair in cases.items())


def physical_fields(grid, counter, eighths):
    info = grid.gridinfo_at_tilename(TILE)
    mapper = grid.get_tile_segbits_at_tilename(TILE)
    fields = {}
    for name, (width, value) in counter_fields(counter, eighths).items():
        for bit in range(width):
            (_, entry), = mapper.feature_to_bits(info.bits, f"{info.tile_type}.MMCME2_ADV.{name}", bit)
            coord = f"{entry.word_column:08x}", entry.word_bit // 32, entry.word_bit % 32
            if coord in fields or not entry.isset:
                raise ValueError(f"Unexpected configuration assignment for {name}[{bit}]")
            fields[coord] = (value >> bit) & 1
    return fields | power_fields(power_positions(grid), 0x9900)


def prediction(folder, cases, reference, bitread, part, grid):
    table = folder / "controls.tsv"
    if table.read_text() != control_table(cases):
        raise ValueError(f"The control matrix changed in {folder}")
    base = read_stream(bitread, part, reference / "base.bit")
    wanted, deltas = {}, {}
    for name, (counter, eighths) in cases.items():
        fields = physical_fields(grid, counter, eighths)
        wanted[name] = to_absolute(fields)
        if counter == "CLKOUT0":
            deltas[name] = to_absolute({coord: value for coord, value in fields.items() if (coord in base) != value})
    return {"part": PART, "tile": TILE, "settings_sha256": digest(table),
            "integer_baseline_sha256": digest(reference / "base.bit"), "checkpoint_sha256": digest(reference / "reference.dcp"),
            "expected_scoped_register_fields": wanted, "complete_output_frame_changes": deltas}


def verify_batch(folder, cases, reference, bitread, part, grid):
    plan_path = folder / "predictions.json"
    plan = prediction(folder, cases, reference, bitread, part, grid)
    if json.loads(plan_path.read_text()) != plan:
        raise ValueError(f"The saved predictions differ in {folder}")
    expected_status = {"base": "generated", **{case: "rejected" if case in REJECTED else "generated" for case in cases}}
    with (folder / "settings.tsv").open() as text:
        rows = list(csv.DictReader(text, delimiter="\t"))
    states = {row["case"]: row["status"] for row in rows}
    if (len(states) != len(rows) or states != expected_status or
            any(row["settings"] != setting(*cases[row["case"]]) for row in rows if row["case"] != "base")):
        raise ValueError(f"Unexpected generated settings or rejected cases in {folder}")
    if "fb_even_other" in cases:
        log = (folder / "native.log").read_text()
        if "PDRC-34" not in log or "1237.500 MHz" not in log or "Rejected fb_even_other" not in log:
            raise ValueError("Missing evidence of the prohibited feedback and input-clock frequency")
    base = read_stream(bitread, part, folder / "base.bit")
    if base != read_stream(bitread, part, reference / "base.bit"):
        raise ValueError(f"The integer baseline changed in {folder}")
    measured, covered = {}, set()
    for name, (counter, eighths) in cases.items():
        if states[name] != "generated":
            continue
        path = folder / f"{name}.bit"
        stream = read_stream(bitread, part, path)
        fields = {coordinate(key): value for key, value in plan["expected_scoped_register_fields"][name].items()}
        checked_bits(stream, fields, name)
        delta = changes(base, stream)
        whole = counter == "CLKOUT0"
        if whole and to_absolute(delta) != plan["complete_output_frame_changes"][name]:
            raise ValueError(f"The complete signed frame delta differs for {name}")
        covered.update(delta.keys() & fields.keys())
        measured[name] = {"bitstream_sha256": digest(path), "counter": counter, "eighths": eighths,
                          "scoped_fields": to_absolute(fields), "complete_frame_delta_checked": whole,
                          "other_changes": to_absolute({key: value for key, value in delta.items() if key not in fields})}
    return {"prediction_sha256": digest(plan_path), "settings_sha256": digest(folder / "settings.tsv"),
            "integer_baseline_sha256": digest(folder / "base.bit"), "cases": measured}, covered


def verify_open(folder, case, build, integer_build, record, bitread, part, grid):
    batch = folder.name
    expected_case = record["batches"][batch]["cases"][case]
    counter, eighths = expected_case["counter"], expected_case["eighths"]
    name, value = setting(counter, eighths).split()
    source = open_source(20).replace(f".{name}(10.0)", f".{name}({value})")
    reference = folder / f"{case}.bit"
    if (digest(reference) != expected_case["bitstream_sha256"] or (build / "source.v").read_text() != source
            or (build / "constraints.xdc").read_text() != open_constraints()):
        raise ValueError(f"The open or native fixture differs for {case}")
    module, = json.loads((build / "routed.json").read_text())["modules"].values()
    if module["cells"]["clocks"]["attributes"]["NEXTPNR_BEL"] != f"{CLOCK_SITE}/MMCME2_ADV":
        raise ValueError("The fractional open build used a different MMCM site")
    native = read_stream(bitread, part, reference)
    opened = read_stream(bitread, part, build / "design.bit")
    fields = physical_fields(grid, counter, eighths)
    checked_bits(native, fields, "Vivado fractional counter")
    checked_bits(opened, fields, "OpenXC7 fractional counter")

    window = grid.gridinfo_at_tilename(TILE).bits[BlockType.CLB_IO_CLK]
    baseline = read_stream(bitread, part, integer_build / "design.bit")
    open_delta = {coord: value for coord, value in changes(baseline, opened).items() if local(coord, window) is not None}
    native_delta = changes(read_stream(bitread, part, folder / "base.bit"), native)
    expected_whole = expected_case["complete_frame_delta_checked"]
    if expected_whole and open_delta != native_delta:
        raise ValueError(f"The complete clock-tile transition differs for {case}")
    for payload in build.glob("encoder.*/project.bin"):
        if (payload.parent / "artifacts.sha256").is_file() and digest(payload) == digest(payload.with_name("reference.bin")):
            break
    else:
        raise ValueError(f"Missing byte-exact Rust assembly for {case}")
    return {**TOOL, "case": case, "batch": batch, "scoped_fields": to_absolute(fields),
            "whole_clock_tile_delta_matches": open_delta == native_delta, "open_clock_tile_delta": to_absolute(open_delta),
            "native_clock_tile_delta": to_absolute(native_delta), "open_bitstream_sha256": digest(build / "design.bit"),
            "native_bitstream_sha256": digest(reference), "source_sha256": digest(build / "source.v"),
            "open_feature_ledger_sha256": digest(build / "feature-ledger.tsv"), "rust_payload_sha256": digest(payload)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "predict", "verify", "prepare-open", "verify-open"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--batch", choices=BATCHES)
    parser.add_argument("--case")
    parser.add_argument("--build", type=Path)
    parser.add_argument("--integer-build", type=Path)
    args = parser.parse_args()
    if args.phase == "prepare":
        args.run.mkdir()
        for name, cases in BATCHES.items():
            folder = args.run / name
            folder.mkdir()
            (folder / "controls.tsv").write_text(control_table(cases))
        return
    if args.phase == "prepare-open":
        if args.batch is None or args.case not in BATCHES[args.batch] or args.case in REJECTED:
            parser.error("prepare-open needs a valid --batch and --case")
        args.run.mkdir()
        name, value = setting(*BATCHES[args.batch][args.case]).split()
        source = open_source(20).replace(f".{name}(10.0)", f".{name}({value})")
        (args.run / "probe.v").write_text(source)
        (args.run / "pins.xdc").write_text(open_constraints())
        return
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    grid = Database(str(root), PART).grid()
    if args.phase == "verify-open":
        if None in (args.batch, args.case, args.build, args.integer_build):
            parser.error("verify-open needs --batch, --case, --build and --integer-build")
        record = json.loads((args.run / "verification.json").read_text())
        if record["status"] != STATUS:
            raise ValueError("Expected the verified fractional waveform record")
        result = verify_open(args.run / args.batch, args.case, args.build, args.integer_build, record, args.openxc7, part, grid)
        print(json_text(result), end="")
        return
    if not args.reference:
        parser.error("predict and verify need the calibrated --reference directory")
    batches, covered = {}, set()
    for name, cases in BATCHES.items():
        folder = args.run / name
        if args.phase == "predict":
            plan = prediction(folder, cases, args.reference, args.openxc7, part, grid)
            with (folder / "predictions.json").open("x") as output:
                output.write(json_text(plan))
        else:
            batches[name], positions = verify_batch(folder, cases, args.reference, args.openxc7, part, grid)
            covered.update(positions)
    if args.phase == "verify":
        result = {**TOOL, "status": STATUS, "site": CLOCK_SITE, "tile": TILE, "batches": batches,
                  "reference_checkpoint_sha256": digest(args.reference / "reference.dcp"),
                  "driver_sha256": digest(Path(__file__).with_name("mmcm_controls_sweep.tcl")),
                  "part_yaml_sha256": digest(part), "rejected_cases": REJECTED,
                  "eighths_range": {"CLKOUT0": [17, 1023], "CLKFBOUT": [81, 93]},
                  "scope": "Fractional output at zero phase and 50 percent duty cycle, and zero-phase feedback counter fields",
                  "controlled_frame_masks": compact_masks(covered), "changed_positions": len(covered)}
        (args.run / "verification.json").write_text(json_text(result))


if __name__ == "__main__":
    main()
