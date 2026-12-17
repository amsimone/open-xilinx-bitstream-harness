#!/usr/bin/env python3
"""Corroborate DSP48E1 MASK and PATTERN fields against the Vivado reference."""

import argparse
import json
from pathlib import Path
import re

from prjxray.db import Database

from compare_fasm_replay import position, route_counts
from lut_bank import PART, digest
from verify_lut_sweep import decode_bits
import xc7target


WIDTH = 48
FIELDS = ("MASK", "PATTERN")
DEFAULTS = {"MASK": 0x3FFFFFFFFFFF, "PATTERN": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    routed = args.build / "routed.json"
    metadata = json.loads((args.build / "build-ledger.json").read_text())
    if metadata["build"]["part"] != PART or metadata["artifacts_sha256"]["routed.json"] != digest(routed):
        raise ValueError("Open routed design differs from the Basys 3 build ledger")
    modules = json.loads(routed.read_text())["modules"]
    cell, = (cell for module in modules.values() for cell in module["cells"].values()
             if cell["type"] == "DSP48E1_DSP48E1")
    site, bel = cell["attributes"]["NEXTPNR_BEL"].split("/")
    properties = args.reference / "hardblock-properties.rpt"
    values = {match[1]: match[2] for match in re.finditer(
        r"^(LOC|REF_NAME|MASK|PATTERN|SEL_PATTERN|SEL_MASK|USE_PATTERN_DETECT)\s+\S+\s+\S+\s+(\S+)$",
        properties.read_text(), re.M)}
    if (values["LOC"] != site or values["REF_NAME"] != bel or values["SEL_PATTERN"] != "PATTERN"
            or values["SEL_MASK"] != "MASK" or values["USE_PATTERN_DETECT"] != "NO_PATDET"):
        raise ValueError("The Vivado DSP site, BEL, or pattern selection differs from the reference scope")
    for prop, default in (("USE_PATTERN_DETECT", "NO_PATDET"), ("SEL_MASK", "MASK"), ("SEL_PATTERN", "PATTERN")):
        if cell["parameters"].get(prop, default).strip() != values[prop]:
            raise ValueError(f"Open and Vivado DSP cells differ in {prop}")
    numeric = {name: int(values[name].split("'h")[1], 16) for name in FIELDS}
    for name in FIELDS:
        parameter = cell["parameters"].get(name)
        if (int(parameter, 2) if parameter is not None else DEFAULTS[name]) != numeric[name]:
            raise ValueError(f"Open and Vivado DSP cells differ in {name}")

    grid = Database(str(root), PART).grid()
    tile, = (name for name in grid.tiles() if site in grid.gridinfo_at_tilename(name).sites)
    info = grid.gridinfo_at_tilename(tile)
    mapper = grid.get_tile_segbits_at_tilename(tile)
    half = int(site.rsplit("Y", 1)[1]) % 2
    expected = {}
    for name in FIELDS:
        for index in range(WIDTH):
            feature = f"{info.tile_type}.DSP48.DSP_{half}.{name}"
            (_, bit), = mapper.feature_to_bits(info.bits, feature, index)
            coord = f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32
            if coord in expected:
                raise ValueError(f"Pattern fields alias at {position(coord)}")
            expected[coord] = bool(numeric[name] & (1 << index)) == bit.isset
    streams = {"open": args.build / "design.bit", "vivado": args.reference / "reference.bit"}
    bitread = args.openxc7 / "bin/bitread"
    hashes = {source: digest(stream) for source, stream in streams.items()}
    if hashes["open"] != metadata["artifacts_sha256"]["design.bit"]:
        raise ValueError("The OpenXC7 bitstream differs from the build ledger")
    for source, stream in streams.items():
        bits = decode_bits(bitread, part, stream)
        mismatches = [coord for coord, value in expected.items() if (coord in bits) != value]
        if mismatches:
            raise ValueError(f"{source} DSP fields disagree at {len(mismatches)} positions")
    record = {
        "part": PART, "site": site, "tile": tile, "bel": bel,
        "scope": "MASK and PATTERN of the routed DSP48E1 with pattern detection disabled",
        "status": "vivado-field-matched", "mapping": "Project X-Ray bit assignments at the common site",
        "vivado": "2026.2", "vivado_build": "6713330",
        "properties": values, "matched_positions": sorted(map(position, expected)),
        "bitstreams_sha256": hashes, "route_counts": route_counts(args.reference / "route-status.rpt"),
        "frame_decoder_part_yaml_sha256": digest(part), "properties_sha256": digest(properties),
        "routed_design_sha256": digest(routed),
    }
    (args.reference / "dsp-pattern-reference.json").write_text(
        json.dumps(record, indent=2, sort_keys=True) + "\n")
    print(f"Corroborated {len(expected)} DSP pattern data positions in both bitstreams")


if __name__ == "__main__":
    main()
