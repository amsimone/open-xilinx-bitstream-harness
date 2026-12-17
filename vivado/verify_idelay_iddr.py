#!/usr/bin/env python3
"""Verify the fixed-route input delay and DDR capture mode sweep."""

import argparse
import csv
import json
from pathlib import Path

from compare_fasm_replay import position, route_counts
from lut_bank import PART, digest
from verify_lut_sweep import decode_bits
from verify_ram_reference import compact_masks
import xc7target


SETTINGS = {
    "baseline": (0, "FALSE", "0", "SAME_EDGE"),
    **{f"tap{tap}": (tap, "FALSE", "0", "SAME_EDGE") for tap in (1, 2, 4, 8, 16)},
    "fast_delay": (0, "TRUE", "0", "SAME_EDGE"),
    "invert_delay": (0, "FALSE", "1", "SAME_EDGE"),
    "opposite": (0, "FALSE", "0", "OPPOSITE_EDGE"),
    "pipelined": (0, "FALSE", "0", "SAME_EDGE_PIPELINED"),
    "held_out": (21, "TRUE", "0", "OPPOSITE_EDGE"),
}
SITE_PAIR = ("IDELAY_X0Y11", "ILOGIC_X0Y11")
COMPONENTS = ("tap1", "tap4", "tap16", "fast_delay", "opposite")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--essential-unmapped", type=Path, required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    run = args.run
    manifest = run / "settings.tsv"
    with manifest.open() as source:
        rows = list(csv.DictReader(source, delimiter="\t"))
    actual = {row["case"]: (int(row["tap"]), row["performance"], row["delay_inverted"], row["ddr_edge"])
              for row in rows}
    if (actual != SETTINGS or len(rows) != len(SETTINGS)
            or {(row["delay_site"], row["capture_site"]) for row in rows} != {SITE_PAIR}):
        raise ValueError("Cases or physical sites differ from the expected test matrix")

    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    bitread = args.openxc7 / "bin/bitread"
    streams = {case: run / f"{case}.bit" for case in SETTINGS}
    baseline = decode_bits(bitread, part, streams["baseline"])
    if baseline != decode_bits(bitread, part, run / "reference.bit"):
        raise ValueError("The unmodified routed probe differs from the sweep baseline")
    changes = {case: decode_bits(bitread, part, path) ^ baseline
               for case, path in streams.items() if case != "baseline"}
    tap_pairs = [coords for name, coords in changes.items() if name.startswith("tap")]
    if (len(set().union(*tap_pairs)) != 2 * len(tap_pairs)
            or any(len(pair) != 2 or len(pair & baseline) != 1 for pair in tap_pairs)):
        raise ValueError("Expected five independent complementary delay tap pairs")
    if any(not coords for coords in changes.values()):
        raise ValueError("A control case did not change any configuration data")
    prediction = set()
    for case in COMPONENTS:
        prediction ^= changes[case]
    residual = prediction ^ changes["held_out"]
    if residual:
        raise ValueError(f"Held-out IDELAY and IDDR frame changes differ at {len(residual)} positions")
    with args.essential_unmapped.open() as source:
        essential = {
            (row["frame"], int(row["word"]), bit)
            for row in csv.DictReader(source, delimiter="\t")
            for bit in range(32) if int(row["essential_mask_without_role"], 16) & (1 << bit)
        }

    varied = set().union(*changes.values())
    result = {
        "part": PART, "vivado": "2026.2", "vivado_build": "6713330",
        "status": "controlled-io-verified",
        "scope": "Input delay and DDR capture controls at the fixed Basys 3 V17 site",
        "settings": SETTINGS,
        "delay_site": SITE_PAIR[0], "capture_site": SITE_PAIR[1],
        "positions": len(varied), "controlled_frame_masks": compact_masks(varied),
        "changes_by_setting": {case: {position(coord): int(coord not in baseline)
                                      for coord in sorted(positions)}
                               for case, positions in changes.items()},
        "held_out_components": COMPONENTS,
        "held_out_result": "exact-decoded-frame-data-match",
        "formerly_unattributed_essential_positions": sorted(map(position, essential & varied)),
        "essential_unmapped_sha256": digest(args.essential_unmapped),
        "frame_decoder_part_yaml_sha256": digest(part),
        "checkpoint_sha256": digest(run / "reference.dcp"),
        "settings_sha256": digest(manifest),
        "driver_sha256": digest(Path(__file__).with_name("idelay_iddr_sweep.tcl")),
        "route_counts": route_counts(run / "route-status.rpt"),
        "bitstreams_sha256": {case: digest(path) for case, path in streams.items()},
    }
    (run / "idelay-iddr-verification.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(f"Verified {len(varied)} positions, including {len(essential & varied)} essential positions")


if __name__ == "__main__":
    main()
