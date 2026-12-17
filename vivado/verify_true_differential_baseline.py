#!/usr/bin/env python3
"""Verify the fixed input-side fields of measured true differential outputs."""

import argparse
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import coordinate
from lut_bank import digest, PART
from slicem_wide_ram import json_text, read_stream, TOOL
from verify_io_differential_slots import to_relative, relative_fields
from verify_pseudo_differential_encoding import OUTPUT_FRAMES, output_fields
import xc7target


INPUT_ONLY = "IOB_Y1.LVCMOS12_LVCMOS15_LVCMOS18_LVCMOS25_LVCMOS33_LVDS_25_LVTTL_SSTL135_SSTL15_TMDS_33.IN_ONLY"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("definitions", type=Path)
    parser.add_argument("bank14_baseline", type=Path)
    parser.add_argument("bank14_cases", type=Path)
    parser.add_argument("bank34", type=Path)
    parser.add_argument("mini_lvds", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    db = xc7target.database(args.openxc7)
    part = db / PART / "part.yaml"
    grid = Database(str(db), PART).grid()
    prefix = "basys3-io-differential-standard-slots"
    sources = ((14, prefix, args.bank14_baseline, args.bank14_cases),
               (34, f"{prefix}-bank34", args.bank34 / "reference.bit", args.bank34),
               (14, f"{prefix}-mini-lvds", args.bank14_baseline, args.mini_lvds))
    initial = None
    banks = {}
    source_hashes = {}
    for bank, name, baseline, cases in sources:
        path = args.definitions / f"{name}.json"
        model = json.loads(path.read_text())
        if (model["part"] != PART or model["part_yaml_sha256"] != digest(part)
                or model["status"] != "controlled-io-differential-slots-verified"
                or model["baseline_sha256"] != digest(baseline)):
            raise ValueError(f"Unexpected true differential evidence in {path}")
        source_hashes[path.name] = digest(path)
        profile = {"pins_by_pair": model["pins_by_pair"], "tiles_by_pair": model["tiles_by_pair"],
                   "baseline_sha256": digest(baseline), "cases": {}}
        if str(bank) in banks:
            profile["cases"] = banks[str(bank)]["cases"]
        banks[str(bank)] = profile
        baseline_bits = read_stream(args.openxc7, part, baseline)
        placement = [grid.gridinfo_at_tilename(tile) for tile in model["tiles_by_pair"]]
        for tile, info in zip(model["tiles_by_pair"], placement):
            geometry = info.bits[BlockType.CLB_IO_CLK]
            actual = output_fields(baseline_bits, geometry)
            if initial is None:
                initial = actual
            if actual != initial:
                raise ValueError(f"The LVDS baseline output fields differ at {tile}")
        for case, row in model["cases"].items():
            stream = cases / f"{case}.bit"
            if digest(stream) != row["bitstream_sha256"]:
                raise ValueError(f"Programming file for {case} changed")
            bits = read_stream(args.openxc7, part, stream)
            delta = {coordinate(coord): value for coord, value in row["predicted"].items()}
            for tile, info in zip(model["tiles_by_pair"], placement):
                window = info.bits[BlockType.CLB_IO_CLK]
                fields = relative_fields(delta, window)
                changed = {coord for coord in fields if coord[0] in OUTPUT_FRAMES}
                if output_fields(bits, window) != initial ^ changed:
                    raise ValueError(f"Absolute true differential output fields differ at {tile} in {case}")
                mapper = grid.get_tile_segbits_at_tilename(tile)
                for feature, enabled in ((INPUT_ONLY, True), ("OUT_DIFF", False)):
                    mapped = mapper.feature_to_bits(info.bits, f"{info.tile_type}.{feature}")
                    for _, bit in mapped:
                        coord = f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32
                        if (coord in bits) != (enabled and bit.isset):
                            raise ValueError(f"{feature} differs from the measured true output at {tile} in {case}")
            profile["cases"][case] = row["bitstream_sha256"]

    data = {**TOOL, "status": "controlled-io-true-differential-baseline-verified",
            "scope": "Absolute IOB33 fields of four true differential output pairs per bank",
            "part_yaml_sha256": digest(part), "relative_frames": OUTPUT_FRAMES,
            "source_models_sha256": source_hashes, "banks": banks,
            "baseline_set_fields": sorted(to_relative(dict.fromkeys(initial, 1)))}
    with args.output.open("x") as output:
        output.write(json_text(data))
    print(f"Verified both LVDS baselines and {sum(len(data['cases']) for data in banks.values())} mixtures")


if __name__ == "__main__":
    main()
