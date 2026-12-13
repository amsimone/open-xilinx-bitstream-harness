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


REVISION = "8a0a5e656e49d292fd845bceab11401158aa2559"
SITE = "XADC_X0Y0"


def plan(repository, registers, first_bit):
    source = subprocess.check_output(["git", "-C", repository, "show",
                                      f"{REVISION}:artix7/segbits_monitor_bot.db"], text=True)
    raw = dict(line.split(maxsplit=1) for line in source.splitlines() if line.strip())
    grid = Database(repository / "artix7", PART).grid()
    monitor = grid.gridinfo_at_tilename("MONITOR_BOT_X46Y79")
    if monitor.sites[SITE] != "XADC":
        raise ValueError("Expected the Basys 3 XADC site")
    window = monitor.bits[BlockType.CLB_IO_CLK]
    positions = {}
    bits = tuple(range(first_bit, 16))
    for register in registers:
        for bit in bits:
            assignment = parsebit(raw[f"MONITOR_BOT.XADC.{register}[{bit}]"])
            if not (assignment.isset and assignment.word_column < window.frames and assignment.word_bit // 32 < window.words):
                raise ValueError(f"Unexpected candidate field assignment for {register}[{bit}]")
            frame = window.base_address + assignment.word_column
            word, offset = divmod(assignment.word_bit, 32)
            positions[register, bit] = f"{frame:08x}_{window.offset + word:03d}_{offset:02d}"
    if len(set(positions.values())) != len(positions):
        raise ValueError("Candidate XADC field positions overlap")

    mask = sum(1 << bit for bit in bits)
    heldout = (0xC170, 0x5320, 0x8AD0)
    cases = {"base": [0] * len(registers), "all_high": [mask] * len(registers),
             "heldout": [(heldout[index % len(heldout)] ^ ((index // len(heldout)) * 0x231)) & mask
                         for index in range(len(registers))]}
    for column in range(len(positions).bit_length()):
        cases[f"code{column}"] = [sum(1 << bit for bit in bits if (row * len(bits) + bit - first_bit + 1) >> column & 1)
                                  for row in range(len(registers))]
    rows = ["\t".join(("case", "site", *registers))]
    delta = {}
    for case, values in cases.items():
        rows.append("\t".join((case, SITE, *(f"16'h{value:04X}" for value in values))))
        delta[case] = {positions[register, bit]: 1 for register, value in zip(registers, values, strict=True)
                       for bit in bits if value >> bit & 1}
    controls = "\n".join(rows) + "\n"
    return controls, {"candidate_revision": REVISION, "controls_sha256": sha256(controls.encode()).hexdigest(),
                      "field_positions": {f"{reg}[{bit}]": coord for (reg, bit), coord in positions.items()},
                      "signed_delta": delta}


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
    if positions & baseline:
        raise ValueError("Expected all selected initialization fields to be clear in the baseline")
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
            "verifier_sha256": digest(Path(__file__)),
            "native_sweep_driver_sha256": digest(Path(__file__).with_name("sweep_hardblock_attributes.tcl"))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("predict", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--registers", nargs="+", default=("INIT_50", "INIT_51", "INIT_52"),
                        choices=tuple(f"INIT_{number:02X}" for number in range(0x50, 0x60)))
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
    part = repository / "artix7" / PART / "part.yaml"
    print(json_text(verify(args.run, args.openxc7, part, expected)), end="")


if __name__ == "__main__":
    main()
