#!/usr/bin/env python3
"""Verify per-pad split termination and buffer-disable settings in two HR banks."""

import argparse
import csv
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import position, route_counts
from lut_bank import PART, digest
from verify_io_pci import layouts
from verify_lut_sweep import decode_bits
from verify_ram_reference import compact_masks
import xc7target


PINS = ("V16", "V17", "U15", "U16", "U19", "V19", "E18", "E19", "W4", "W5")
TERMINATIONS = {"0": "NONE", "4": "UNTUNED_SPLIT_40", "5": "UNTUNED_SPLIT_50", "6": "UNTUNED_SPLIT_60"}
DISABLE_MODES = {"1": "TRUE", "0": "FALSE", "t": "T_CONTROL"}
CASES = {
    "baseline": ("1" * 10, "0" * 10), "constant_on": ("0" * 10, "0" * 10),
    "t_control": ("t" * 10, "0" * 10),
    **{f"split{term}0": ("1" * 10, term * 10) for term in ("4", "5", "6")},
    "held_a": ("0t11t01t01", "4056046056"),
    "held_b": ("t10t10t10t", "0540650640"),
}


def compare_xray(database, windows, baseline, changes):
    checked = 0
    differences = []
    for pin, (kind, layout) in windows.items():
        tile_type, half, _ = kind.split(".")
        mapper = database.get_tile_segbits(tile_type)
        prefix = f"{tile_type}.IOB_Y{half}.IN_TERM."
        geometry = {BlockType.CLB_IO_CLK: layout}
        config = {}
        for term, name in TERMINATIONS.items():
            config[term] = {(f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32): int(bit.isset)
                            for _, bit in mapper.feature_to_bits(geometry, prefix + name)}
        for term, values in config.items():
            expected = {coord: value for coord, value in values.items() if config["0"][coord] != value}
            actual = {coord: int(coord not in baseline) for coord in changes[pin][term]}
            if actual == expected:
                checked += 1
            else:
                differences.append({"pin": pin, "termination": TERMINATIONS[term],
                                    "positions": sorted(position(coord) for coord in actual.keys() | expected.keys()
                                                        if actual.get(coord) != expected.get(coord))})
    return {"signed_matches": checked, "differences": differences}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--essential-unmapped", type=Path, required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    run = args.run
    settings = run / "cases.tsv"
    expected = [(case, pin, DISABLE_MODES[mode], TERMINATIONS[term])
                for case, (modes, terms) in CASES.items() for pin, mode, term in zip(PINS, modes, terms)]
    with settings.open() as source:
        reader = csv.DictReader(source, delimiter="\t")
        actual = [tuple(row[key] for key in ("case", "pin", "use_ibufdisable", "in_term")) for row in reader]
    if actual != expected:
        raise ValueError("Vivado did not apply the complete termination and disable matrix")

    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    package = part.with_name("package_pins.csv")
    database = Database(str(root), PART)
    windows = layouts(package, database, {pin: (pin, "bidir") for pin in PINS})
    control_windows = {}
    for pin, (kind, layout) in windows.items():
        _, half, _ = kind.split(".")
        first_word = layout.offset + (2 if half == "0" else 0)
        for minor in range(layout.frames):
            for word in range(first_word, first_word + 2):
                key = f"{layout.base_address + minor:08x}", word
                if key in control_windows:
                    raise ValueError(f"The pad windows overlap at {key}")
                control_windows[key] = pin

    bitread = args.openxc7 / "bin/bitread"
    streams = {case: run / f"{case}.bit" for case in CASES}
    streams["reference"] = run / "reference.bit"
    data = {case: decode_bits(bitread, part, stream) for case, stream in streams.items()}
    baseline = data["baseline"]
    unchanged = ("reference", "constant_on", "t_control")
    if any(data[case] != baseline for case in unchanged):
        raise ValueError("A nominally unchanged buffer image differs from the baseline")
    changes = {pin: {term: set() for term in TERMINATIONS} for pin in PINS}
    for term in ("4", "5", "6"):
        for coord in baseline ^ data[f"split{term}0"]:
            pin = control_windows.get(coord[:2])
            if pin is None:
                raise ValueError(f"A split setting changed data outside the tested pad windows at {position(coord)}")
            changes[pin][term].add(coord)
        if any(not terms[term] for terms in changes.values()):
            raise ValueError(f"Split termination {term}0 was not observed at every nominated pad")
    held_out = ("held_a", "held_b")
    for case in held_out:
        varied = set().union(*(changes[pin][term] for pin, term in zip(PINS, CASES[case][1])))
        residual = baseline ^ varied ^ data[case]
        if residual:
            raise ValueError(f"The mixed termination case {case} differs at {len(residual)} positions")

    with args.essential_unmapped.open() as source:
        pending = {(row["frame"], int(row["word"]), bit)
                   for row in csv.DictReader(source, delimiter="\t") for bit in range(32)
                   if int(row["essential_mask_without_role"], 16) & (1 << bit)}
    positions = set().union(*(delta for terms in changes.values() for delta in terms.values()))
    driver = Path(__file__).with_name("io_buffer_disable_sweep.tcl")
    record = {
        "part": PART, "vivado": "2026.2", "vivado_build": "6713330", "status": "controlled-io-verified",
        "scope": "Bidirectional SSTL15 split termination at ten fixed HR I/O pads with routed disable control pins",
        "pins": PINS, "positions": len(positions), "controlled_frame_masks": compact_masks(positions),
        "whole_frame_matches_for_buffer_disable_settings": list(unchanged[1:]),
        "held_out_matches": list(held_out),
        "project_xray_comparison": compare_xray(database, windows, baseline, changes),
        "changes_by_pin": {pin: {TERMINATIONS[term]: {position(coord): int(coord not in baseline)
                                                     for coord in sorted(delta)} for term, delta in terms.items()}
                           for pin, terms in changes.items()},
        "formerly_unattributed_essential_positions": sorted(map(position, pending & positions)),
        "essential_unmapped_sha256": digest(args.essential_unmapped), "part_yaml_sha256": digest(part),
        "package_sha256": digest(package), "driver_sha256": digest(driver),
        "source_sha256": digest(driver.with_name("io_buffer_disable_probe.v")),
        "constraints_sha256": digest(driver.with_name("io_buffer_disable_pins.xdc")),
        "checkpoint_sha256": digest(run / "reference.dcp"), "settings_sha256": digest(settings),
        "vivado_reported_internal_vref_ignored": "INTERNAL_VREF constraint on I/O bank" in (run / "console.log").read_text(),
        "bitstreams_sha256": {case: digest(stream) for case, stream in streams.items()},
        "route_counts": route_counts(run / "route-status.rpt"),
    }
    (run / "io-buffer-disable-verification.json").write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")
    print(f"Verified {len(positions)} split-termination positions, including {len(pending & positions)} essential")


if __name__ == "__main__":
    main()
