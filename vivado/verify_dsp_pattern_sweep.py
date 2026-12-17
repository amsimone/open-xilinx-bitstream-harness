#!/usr/bin/env python3
"""Recover the DSP48E1 pattern and mask bits from packed test patterns."""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
from random import Random

from prjxray.db import Database

from compare_fasm_replay import position, route_counts
from lut_bank import PART, digest
from verify_dsp_pattern_reference import FIELDS, WIDTH
from verify_lut_sweep import decode_bits
from verify_ram_reference import compact_masks
import xc7target


SITE = "DSP48_X0Y8"
PLANES = (len(FIELDS) * WIDTH).bit_length()


def patterns():
    cases = {"zero": (0, 0, "PATDET")}
    for plane in range(PLANES):
        numbers = [sum(1 << bit for bit in range(WIDTH) if (index * WIDTH + bit + 1) >> plane & 1)
                   for index in range(len(FIELDS))]
        cases[f"plane{plane}"] = (*numbers, "PATDET")
    random = Random(1739)
    held_out = tuple(random.getrandbits(WIDTH) for _ in FIELDS)
    cases.update(held_out=(*held_out, "PATDET"), disabled_zero=(0, 0, "NO_PATDET"),
                 disabled_held=(*held_out, "NO_PATDET"))
    return cases


def effective_changes(roles, values):
    return {roles[index * WIDTH + bit] for index, value in enumerate(values)
            for bit in range(WIDTH) if value >> bit & 1}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    run = args.run
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    cases = patterns()
    plan = "case\tmask\tpattern\tmode\n" + "".join(f"{name}\t{mask:012X}\t{pattern:012X}\t{mode}\n"
                                                 for name, (mask, pattern, mode) in cases.items())
    plan_path = run / "plan.tsv"
    if args.phase == "prepare":
        run.mkdir(exist_ok=True)
        if not plan_path.exists():
            plan_path.write_text(plan)
    if plan_path.read_text() != plan:
        raise ValueError("The DSP sweep plan differs from the coded settings")

    driver = Path(__file__).with_name("dsp_pattern_sweep.tcl")
    evidence = {
        "part": PART, "vivado": "2026.2", "vivado_build": "6713330", "site": SITE,
        "checkpoint_sha256": digest(args.checkpoint), "driver_sha256": digest(driver),
        "plan_sha256": digest(plan_path), "frame_decoder_part_yaml_sha256": digest(part),
    }
    snapshot = run / "experiment.json"
    recorded = json.dumps(evidence, indent=2, sort_keys=True) + "\n"
    if args.phase == "prepare":
        if not snapshot.exists():
            snapshot.write_text(recorded)
    if snapshot.read_text() != recorded:
        raise ValueError("The recorded DSP experiment inputs changed")
    if args.phase == "prepare":
        return
    settings = run / "settings.tsv"
    with settings.open() as source:
        observed = [(row["case"], (int(row["mask"], 16), int(row["pattern"], 16), row["mode"]))
                    for row in csv.DictReader(source, delimiter="\t")]
    if observed != list(cases.items()):
        raise ValueError("Vivado did not emit the complete test matrix")

    bitread = args.openxc7 / "bin/bitread"
    streams = {name: run / f"{name}.bit" for name in cases}
    baseline = decode_bits(bitread, part, streams["zero"])
    codes = defaultdict(int)
    for plane in range(PLANES):
        for coord in baseline ^ decode_bits(bitread, part, streams[f"plane{plane}"]):
            codes[coord] |= 1 << plane
    if (len(codes) != len(FIELDS) * WIDTH or set(codes.values()) != set(range(1, len(codes) + 1))
            or not codes.keys().isdisjoint(baseline)):
        raise ValueError("The pattern did not resolve one uniquely coded set bit per control")
    roles = {index - 1: coord for coord, index in codes.items()}
    expected = effective_changes(roles, cases["held_out"][:2])
    if decode_bits(bitread, part, streams["held_out"]) != baseline ^ expected:
        raise ValueError("The enabled held-out frame image does not match")
    disabled = decode_bits(bitread, part, streams["disabled_zero"])
    mode = disabled ^ baseline
    if not mode.isdisjoint(codes) or decode_bits(bitread, part, streams["disabled_held"]) != disabled ^ expected:
        raise ValueError("The disabled held-out case changes the encoding of the pattern fields")

    grid = Database(str(root), PART).grid()
    tile, = (name for name in grid.tiles() if SITE in grid.gridinfo_at_tilename(name).sites)
    info = grid.gridinfo_at_tilename(tile)
    mapper = grid.get_tile_segbits_at_tilename(tile)
    assignments = {}
    for index, coord in sorted(roles.items()):
        field, bit_index = FIELDS[index // WIDTH], index % WIDTH
        (_, bit), = mapper.feature_to_bits(info.bits, f"{info.tile_type}.DSP48.DSP_0.{field}", bit_index)
        if not bit.isset or coord != (f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32):
            raise ValueError(f"Project X-Ray assignment differs for {field}[{bit_index}]")
        assignments[f"{field}[{bit_index}]"] = position(coord)
    varied = set(codes) | mode
    evidence.update(
        status="controlled-dsp-pattern-verified",
        scope="Per-bit DSP48E1 MASK and PATTERN and pattern detection mode at a fixed site",
        tile=tile, positions=len(varied), data_roles=assignments,
        pattern_detection_disabled_positions=sorted(map(position, mode & disabled)),
        pattern_detection_enabled_positions=sorted(map(position, mode & baseline)),
        controlled_frame_masks=compact_masks(varied),
        held_out_results={"PATDET": "exact-decoded-frame-data-match", "NO_PATDET": "exact-decoded-frame-data-match"},
        bitstreams_sha256={case: digest(path) for case, path in streams.items()},
        route_counts=route_counts(run / "route-status.rpt"), settings_sha256=digest(settings),
    )
    (run / "dsp-pattern-verification.json").write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
    print(f"Verified {len(codes)} pattern and mask positions and {len(mode)} mode positions")


if __name__ == "__main__":
    main()
