#!/usr/bin/env python3
"""Verify the absolute output fields of the measured pseudo-differential cases."""

import argparse
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from lut_bank import digest, PART
from slicem_wide_ram import json_text, read_stream, TOOL
from transfer_io_differential_slots import relative
from verify_io_differential_slots import relative_fields, to_relative
from verify_io_pseudo_differential import STANDARDS
import xc7target


OUTPUT_FRAMES = (38, 39)
BASELINE = "DIFF_HSTL_I"


def output_fields(bits, window):
    selected = {coord: 1 for coord in bits if int(coord[0], 16) - window.base_address in OUTPUT_FRAMES}
    return frozenset(relative_fields(selected, window))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("definitions", type=Path)
    parser.add_argument("uniform", type=Path)
    parser.add_argument("bank14", type=Path)
    parser.add_argument("bank34", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    db = xc7target.database(args.openxc7)
    part = db / PART / "part.yaml"
    grid = Database(str(db), PART).grid()
    names = {bank: f"basys3-io-pseudo-differential-bank{bank}.json" for bank in (14, 34)}
    models = {bank: json.loads((args.definitions / name).read_text()) for bank, name in names.items()}
    for bank, model in models.items():
        if (model["part"] != PART or model["bank"] != bank or model["part_yaml_sha256"] != digest(part)
                or model["status"] != "controlled-io-pseudo-differential-verified"):
            raise ValueError(f"Expected the verified pseudo-differential Bank {bank} model")
    left = models[14]
    models_sha256 = {name: digest(args.definitions / name) for name in names.values()}
    if models[34]["source_model_sha256"] != models_sha256[names[14]]:
        raise ValueError("Bank 34 was verified against a different Bank 14 model")
    baseline = args.uniform / f"{STANDARDS[BASELINE]}.bit"
    original = read_stream(args.openxc7, part, baseline)
    pilot = grid.gridinfo_at_tilename(left["tiles_by_pair"][0]).bits[BlockType.CLB_IO_CLK]
    initial = output_fields(original, pilot)
    patterns = {}
    for mode, values in left["relative_assignments"].items():
        delta = relative(values)
        if (any(minor not in OUTPUT_FRAMES for minor, _, _ in delta)
                or any((coord in initial) == bool(value) for coord, value in delta.items())):
            raise ValueError(f"Unexpected signed IOB output fields for {mode}")
        patterns[mode] = initial ^ delta.keys()

    verified = {}
    for bank, location in ((14, args.bank14), (34, args.bank34)):
        model = models[bank]
        windows = [grid.gridinfo_at_tilename(tile).bits[BlockType.CLB_IO_CLK] for tile in model["tiles_by_pair"]]
        inputs = {case: (location / f"{case}.bit", row["bitstream_sha256"], row["modes"])
                  for case, row in model["cases"].items()}
        if bank == 14:
            for mode, case in STANDARDS.items():
                inputs[case] = (args.uniform / f"{case}.bit", model["uniform_inputs_sha256"][mode], [mode] * len(windows))
        else:
            inputs["hstl-i"] = (location / "reference.bit", model["baseline_sha256"], [BASELINE] * len(windows))
        proof = {}
        for case, (path, expected_hash, modes) in inputs.items():
            if digest(path) != expected_hash:
                raise ValueError(f"Programming file for Bank {bank} case {case} changed")
            bits = read_stream(args.openxc7, part, path)
            for window, mode in zip(windows, modes):
                if output_fields(bits, window) != patterns[mode]:
                    raise ValueError(f"Bank {bank} case {case} has different absolute IOB output fields")
            proof[case] = {"modes": modes, "bitstream_sha256": expected_hash}
        verified[str(bank)] = {"pins_by_pair": model["pins_by_pair"], "tiles_by_pair": model["tiles_by_pair"], "cases": proof}

    record = {**TOOL, "status": "controlled-io-pseudo-differential-output-encoding-verified",
              "scope": "Absolute IOB33 output-pair fields at four fixed pairs per bank",
              "part_yaml_sha256": digest(part), "relative_frames": OUTPUT_FRAMES,
              "source_models_sha256": models_sha256, "banks": verified,
              "relative_set_fields": {mode: sorted(to_relative(dict.fromkeys(fields, 1)))
                                      for mode, fields in patterns.items()}}
    with args.output.open("x") as stream:
        stream.write(json_text(record))
    print(f"Verified absolute IOB output fields in {sum(len(data['cases']) for data in verified.values())} bitstreams")


if __name__ == "__main__":
    main()
