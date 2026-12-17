#!/usr/bin/env python3
"""Verify candidate XADC initialization bits on a routed Basys 3 checkpoint."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from prjxray.db import Database
from prjxray.grid_types import BlockType
from prjxray.tile_segbits import parsebit

from compare_fasm_replay import coordinate, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


REVISION = "8a0a5e656e49d292fd845bceab11401158aa2559"
SITE = "XADC_X0Y0"
REGISTER_DEFAULTS = {"INIT_42": 0x0800}


def monitor_database(repository):
    source = subprocess.check_output(["git", "-C", repository, "show",
                                      f"{REVISION}:{xc7target.family()}/segbits_monitor_bot.db"], text=True)
    raw = dict(line.split(maxsplit=1) for line in source.splitlines() if line.strip())
    grid = Database(repository / xc7target.family(), PART).grid()
    monitor = grid.gridinfo_at_tilename("MONITOR_BOT_X46Y79")
    if monitor.sites[SITE] != "XADC":
        raise ValueError("Expected the Basys 3 XADC site")
    return raw, monitor.bits[BlockType.CLB_IO_CLK]


def monitor_position(window, token):
    assignment = parsebit(token)
    if not (assignment.isset and assignment.word_column < window.frames and assignment.word_bit // 32 < window.words):
        raise ValueError(f"Unexpected XADC field assignment {token}")
    frame = window.base_address + assignment.word_column
    word, offset = divmod(assignment.word_bit, 32)
    return f"{frame:08x}_{window.offset + word:03d}_{offset:02d}"


def plan(repository, registers, first_bit):
    raw, window = monitor_database(repository)
    positions = {}
    bits = tuple(range(first_bit, 16))
    for register in registers:
        for bit in bits:
            positions[register, bit] = monitor_position(window, raw[f"MONITOR_BOT.XADC.{register}[{bit}]"])
    if len(set(positions.values())) != len(positions):
        raise ValueError("Candidate XADC field positions overlap")

    mask = sum(1 << bit for bit in bits)
    defaults = [REGISTER_DEFAULTS.get(register, 0) for register in registers]
    fixed = [value & ~mask for value in defaults]
    heldout = (0xC170, 0x5320, 0x8AD0)
    cases = {
        "base": defaults,
        "all_high": [value | mask for value in fixed],
        "heldout": [value | ((heldout[index % len(heldout)] ^ ((index // len(heldout)) * 0x231)) & mask)
                    for index, value in enumerate(fixed)],
    }
    for column in range(len(positions).bit_length()):
        cases[f"code{column}"] = [
            value | sum(1 << bit for bit in bits if (row * len(bits) + bit - first_bit + 1) >> column & 1)
            for row, value in enumerate(fixed)
        ]
    rows = ["\t".join(("case", "site", *registers))]
    delta = {}
    for case, values in cases.items():
        rows.append("\t".join((case, SITE, *(f"16'h{value:04X}" for value in values))))
        delta[case] = {positions[register, bit]: value >> bit & 1
                       for register, value, original in zip(registers, values, defaults, strict=True)
                       for bit in bits if (value ^ original) >> bit & 1}
    controls = "\n".join(rows) + "\n"
    prediction = {"candidate_revision": REVISION, "controls_sha256": sha256(controls.encode()).hexdigest(),
                  "field_positions": {f"{reg}[{bit}]": coord for (reg, bit), coord in positions.items()},
                  "signed_delta": delta}
    baseline_ones = sorted(positions[register, bit] for register, value in zip(registers, defaults, strict=True)
                           for bit in bits if value >> bit & 1)
    if baseline_ones:
        prediction["baseline_ones"] = baseline_ones
    return controls, prediction


def verify(run, toolchain, part, expected):
    reference = run / "reference.bit"
    sweep = run / "sweep"
    controls = run / "controls.tsv"
    if digest(controls) != expected["controls_sha256"] or controls.read_text().lower() != (sweep / "settings.tsv").read_text().lower():
        raise ValueError("The effective native settings differ from the sealed XADC experiment")
    baseline = read_stream(toolchain, part, reference)
    if read_stream(toolchain, part, sweep / "base.bit") != baseline:
        raise ValueError("The unchanged XADC checkpoint produced different frame data")
    positions = {coordinate(p) for p in expected["field_positions"].values()}
    baseline_ones = expected.get("baseline_ones", [])
    if positions & baseline != {coordinate(p) for p in baseline_ones}:
        raise ValueError("Selected initialization fields differ from the expected baseline state")
    cases = {}
    for name, prediction in expected["signed_delta"].items():
        bitstream = sweep / f"{name}.bit"
        delta = to_absolute(changes(baseline, read_stream(toolchain, part, bitstream)))
        if delta != prediction:
            raise ValueError(f"Unexpected XADC frame changes in {name}: {delta.items() ^ prediction.items()}")
        cases[name] = {"bitstream_sha256": digest(bitstream), "changed_positions": delta}
    return {**TOOL, "status": "controlled-xadc-init-verified", "scope": "XADC initialization fields tested on a fixed native route",
            "candidate_revision": REVISION, "predictions_sha256": digest(run / "predictions.json"),
            "controls_sha256": digest(controls), "baseline_bitstream_sha256": digest(reference),
            "route_counts": route_counts(run / "route-status.rpt"), "field_positions": expected["field_positions"],
            "positions": len(positions), "controlled_frame_masks": compact_masks(positions), "cases": cases,
            **({"baseline_ones": baseline_ones} if baseline_ones else {}),
            "verifier_sha256": digest(Path(__file__)),
            "native_sweep_driver_sha256": digest(Path(__file__).with_name("sweep_hardblock_attributes.tcl"))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("predict", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--registers", nargs="+", default=("INIT_50", "INIT_51", "INIT_52"),
                        choices=tuple(f"INIT_{number:02X}" for number in range(0x40, 0x60)))
    parser.add_argument("--first-bit", type=int, default=4, choices=range(16))
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if len(set(args.registers)) != len(args.registers):
        parser.error("registers must be distinct")
    repository = args.openxc7 / "share/prjxray-db"
    controls, expected = plan(repository, args.registers, args.first_bit)
    sealed = args.run / "predictions.json"
    if args.phase == "predict":
        with (args.run / "controls.tsv").open("x") as output:
            output.write(controls)
        with sealed.open("x") as output:
            output.write(json_text(expected))
        return
    if json.loads(sealed.read_text()) != expected:
        raise ValueError("The XADC frame predictions differ from the sealed plan")
    part = repository / xc7target.family() / PART / "part.yaml"
    print(json_text(verify(args.run, args.openxc7, part, expected)), end="")


if __name__ == "__main__":
    main()
