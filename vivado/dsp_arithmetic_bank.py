#!/usr/bin/env python3
"""Measure DSP48E1 SIMD and multiplier selection at fixed arithmetic sites."""

import argparse
import json
from pathlib import Path
from random import Random

from prjxray.db import Database

from compare_fasm_replay import coordinate, position, route_counts
from dsp_pattern_bank import coded_sites, inventory, source_text, transfer_sites
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_ram_reference import compact_masks
import xc7target


MODES = {"single": ("NONE", "ONE48"), "dual": ("NONE", "TWO24"),
         "quad": ("NONE", "FOUR12"), "dynamic": ("DYNAMIC", "ONE48")}


def variants(sites, transfer):
    rows = {mode: dict.fromkeys(sites, mode) for mode in MODES}
    if transfer:
        random = Random(6702)
        rows["held_out"] = {site: random.choice(tuple(MODES)) for site in sites}
    return rows


def matrix(rows):
    return "case\tsite\tUSE_MULT\tUSE_SIMD\n" + "".join(
        "\t".join((case, site, *MODES[setting])) + "\n"
        for case, locations in rows.items() for site, setting in locations.items())


def verilog(sites, transfer):
    base = (source_text(sites)
            .replace('.USE_PATTERN_DETECT("PATDET")',
                     '.USE_MULT("NONE"), .USE_SIMD("ONE48"), .MREG(0), .USE_PATTERN_DETECT("PATDET")')
            .replace(".OPMODE(7'b0000101)", ".OPMODE(7'b0110011)"))
    if transfer:
        return base.replace(".C(48'b0)", ".C({47'b0, switch0 ^ switch1})")
    return (base.replace("{29'b0, switch0}", "{30{switch0}}")
            .replace("{17'b0, switch1}", "{18{switch1}}")
            .replace(".C(48'b0)", ".C({48{switch0 ^ switch1}})"))


def extraction(sites, streams):
    templates = {kind: {mode: {} for mode in MODES} for _, kind, _ in sites.values()}
    windows = {}
    for _, kind, layout in sites.values():
        first_word = int(kind[-1]) * 5
        for frame in range(layout.frames):
            for word in range(first_word, first_word + 5):
                absolute = f"{layout.base_address + frame:08x}", layout.offset + word
                windows[absolute] = kind, frame, word
    baseline = streams["single"]
    for mode, observed in streams.items():
        for frame, word, bit in sorted(baseline ^ observed):
            if (frame, word) not in windows:
                raise ValueError(f"Arithmetic change escapes its DSP window at {position((frame, word, bit))}")
            kind, local_frame, local_word = windows[frame, word]
            templates[kind][mode][f"{local_frame:02d}_{local_word * 32 + bit:03d}"] = int((frame, word, bit) in observed)
    expected = {"single": 0, "dual": 1, "quad": 3, "dynamic": 1}
    if any({name: len(fields) for name, fields in modes.items()} != expected for modes in templates.values()):
        raise ValueError("Unexpected sizes in the DSP arithmetic encoding")
    return templates


def predictions(sites, rows, templates):
    plan = {}
    for case, locations in rows.items():
        assigned = {}
        for site, setting in locations.items():
            _, kind, layout = sites[site]
            for field, value in templates[kind][setting].items():
                minor, local = map(int, field.split("_"))
                coords = f"{layout.base_address + minor:08x}", layout.offset + local // 32, local % 32
                absolute = position(coords)
                if absolute in assigned:
                    raise ValueError(f"DSP arithmetic sites overlap at {absolute}")
                assigned[absolute] = value
        plan[case] = assigned
    return plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "verify"))
    parser.add_argument("sites", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--batch", type=int, choices=(1, 2))
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if (args.model is None) != (args.batch is None):
        parser.error("a transfer requires both a measured model and a batch number")
    db = xc7target.database(args.openxc7)
    part = db / PART / "part.yaml"
    database = Database(str(db), PART)
    all_sites = inventory(args.sites, database)
    sites = transfer_sites(all_sites, args.batch) if args.model else coded_sites(all_sites)
    rows = variants(sites, args.model)
    evidence = {**TOOL, "scope": "Fixed-layout DSP48E1 arithmetic modes with a concatenated A:B adder",
                "sites": list(sites), "part_yaml_sha256": digest(part), "batch": args.batch}
    if args.model:
        model = json.loads(args.model.read_text())
        if (model["part"] != PART or model["status"] != "controlled-dsp-arithmetic-extracted"
                or model["part_yaml_sha256"] != digest(part)):
            raise ValueError("Expected a measured DSP48E1 arithmetic model")
        evidence["model_sha256"] = digest(args.model)
        estimates = predictions(sites, rows, model["templates"])
    if args.phase == "prepare":
        args.run.mkdir(exist_ok=True)
        (args.run / "bank.v").write_text(verilog(sites, args.model))
        (args.run / "matrix.tsv").write_text(matrix(rows))
        if args.model:
            (args.run / "expected-arithmetic.json").write_text(json_text(estimates))
        return
    executed = (args.run / "settings.tsv").read_text().splitlines()
    planned = matrix(rows).splitlines()
    if executed[0] != planned[0] or any(row not in executed for row in planned[1:]):
        raise ValueError("The measured DSP arithmetic settings differ from their plan")
    if args.model and json.loads((args.run / "expected-arithmetic.json").read_text()) != estimates:
        raise ValueError("The recorded DSP arithmetic predictions changed")
    baseline = read_stream(args.openxc7, part, args.run / "reference.bit")
    streams = {mode: read_stream(args.openxc7, part, args.run / f"{mode}.bit") for mode in rows}
    if streams["single"] != baseline:
        raise ValueError("The arithmetic baseline configuration changed")
    if args.model:
        status = "controlled-dsp-arithmetic-transferred"
    else:
        status = "controlled-dsp-arithmetic-extracted"
        evidence["templates"] = extraction(sites, streams)
        estimates = predictions(sites, rows, evidence["templates"])
    verified = set()
    for mode, rules in estimates.items():
        fields = {coordinate(name): value for name, value in rules.items()}
        observed = streams[mode]
        if baseline ^ observed != fields.keys() or any((coord in observed) != value for coord, value in fields.items()):
            raise ValueError(f"Expected frame data differ for arithmetic mode {mode}")
        verified.update(fields)
    evidence.update(status=status, positions=len(verified), controlled_frame_masks=compact_masks(verified),
                    checkpoint_sha256=digest(args.run / "reference.dcp"),
                    route_counts=route_counts(args.run / "route-status.rpt"),
                    inputs_sha256={name: digest(args.run / name) for name in ("matrix.tsv", "settings.tsv")},
                    bitstreams_sha256={mode: digest(args.run / f"{mode}.bit") for mode in rows})
    (args.run / "dsp-arithmetic-verification.json").write_text(json_text(evidence))
    print(f"Verified {len(verified)} DSP arithmetic mode positions at {len(sites)} sites")


if __name__ == "__main__":
    main()
