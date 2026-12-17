#!/usr/bin/env python3
"""Verify SRL output mux assignments and the independent A5FF input bit."""

import argparse
import json
from pathlib import Path
import re

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import position, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, checked_bits, json_text, read_stream
from verify_ram_reference import compact_masks
import xc7target


TILE_TYPES = ("CLBLM_L", "CLBLM_R")
DOUT = "SLICEM_X0.DOUTMUX.MC31"
A5FF = "SLICEM_X0.A5FFMUX.IN_B"
DX = "SLICEM_X0.DFFMUX.DX"
LOCAL = "SLICEM_X0.DFFMUX.MC31"


def relative(db, kind, feature):
    segbits = db.get_tile_segbits(kind).segbits[BlockType.CLB_IO_CLK]
    return {f"{bit.word_column:02d}_{bit.word_bit:02d}": int(bit.isset)
            for bit in segbits[f"{kind}.{feature}"]}


def corrections(db):
    records = {}
    for kind in TILE_TYPES:
        source = relative(db, kind, DOUT)
        shared = relative(db, kind, A5FF)
        if shared != {"30_10": 1}:
            raise ValueError(f"Unexpected A5FFMUX.IN_B template for {kind}")
        effective = {key: value for key, value in source.items() if key not in shared}
        if effective != {"30_51": 0, "30_52": 1, "30_56": 0, "30_57": 1}:
            raise ValueError(f"Unexpected DOUTMUX.MC31 template for {kind}")
        records[f"{kind}.{DOUT}"] = {
            "upstream_bits": [f"{'' if value else '!'}{key}" for key, value in sorted(source.items())],
            "bits": [f"{'' if value else '!'}{key}" for key, value in sorted(effective.items())],
        }
    return records


def absolute(grid, tile, feature):
    info = grid.gridinfo_at_tilename(tile)
    mapper = grid.get_tile_segbits_at_tilename(tile)
    return {(f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32): int(bit.isset)
            for _, bit in mapper.feature_to_bits(info.bits, f"{info.tile_type}.{feature}")}


def probe(db, openxc7, part, run, mode):
    grid = db.grid()
    filename = f"slicem_mc31_{mode}_probe.v"
    source = run / "probe.v"
    if source.read_bytes() != Path(__file__).with_name(filename).read_bytes():
        raise ValueError(f"Evidentiary source differs from {filename}")
    sites = list(dict.fromkeys(re.findall(r'LOC = "(SLICE_X\d+Y\d+)"', source.read_text())))
    if (run / "sites.txt").read_text().splitlines() != sites or len(sites) != (8 if mode == "a5ff" else 4):
        raise ValueError(f"Unexpected {mode} test sites")
    by_site = {site: tile for tile in grid.tiles()
               for site, typ in grid.gridinfo_at_tilename(tile).sites.items() if typ == "SLICEM"}
    pips = set((run / "site-pips.txt").read_text().splitlines())
    bits = read_stream(openxc7, part, run / "reference.bit")
    tested = {}
    positions = set()
    for index, site in enumerate(sites):
        tile = by_site[site]
        tail = bool(index & 1) if mode == "a5ff" else index < 2
        if mode == "register":
            choice = "MC31" if tail else "DX"
            expected_pips = {f"{site}/DFFMUX:{choice}"}
            expected = absolute(grid, tile, LOCAL if tail else DX)
            other = absolute(grid, tile, DX if tail else LOCAL)
            positions.update(coord for coord, value in expected.items() if other[coord] != value)
        else:
            expected_pips = {f"{site}/DOUTMUX:MC31"} if tail else set()
            a5ff = absolute(grid, tile, A5FF)
            corrected = {coord: value for coord, value in absolute(grid, tile, DOUT).items() if coord not in a5ff}
            expected = {coord: value if tail else 0 for coord, value in corrected.items()}
            positions.update(coord for coord, value in corrected.items() if value)
            if mode == "a5ff":
                use_ff = bool(index & 2)
                if use_ff:
                    expected_pips.add(f"{site}/A5FFMUX:IN_B")
                expected.update(dict.fromkeys(a5ff, int(use_ff)))
                positions.update(a5ff)
        if {pip for pip in pips if pip.startswith(f"{site}/")} != expected_pips:
            raise ValueError(f"The {mode} fixture used unexpected site paths at {site}")
        checked_bits(bits, expected, f"{mode} mux fixture at {site}")
        tested[site] = {
            "tile": tile, "mc31": tail, "site_pips": sorted(expected_pips),
            "assignments": {position(coord): value for coord, value in expected.items()},
        }
    return {
        "sites": tested, "route_counts": route_counts(run / "route-status.rpt"),
        "evidence_sha256": {name: digest(run / name) for name in ("reference.bit", "reference.dcp", "probe.v",
                                                                  "site-pips.txt", "sites.txt", "inspect.tcl")},
    }, positions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("a5ff", type=Path)
    parser.add_argument("fabric", type=Path)
    parser.add_argument("register", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    db = Database(str(part.parent.parent), PART)
    cases, measured = {}, set()
    for mode, run in (("a5ff", args.a5ff), ("fabric", args.fabric), ("register", args.register)):
        cases[mode], coords = probe(db, args.openxc7, part, run, mode)
        measured.update(coords)
    result = {
        **TOOL, "status": "controlled-slicem-mc31-mux-verified",
        "scope": "MC31 fabric and register output choices and an independent A5FFMUX.IN_B control",
        "positions": len(measured), "controlled_frame_masks": compact_masks(measured),
        "feature_corrections": corrections(db), "verified_cases": cases,
    }
    args.output.write_text(json_text(result))
    print(f"Verified {len(measured)} controlled MC31 and A5FFMUX positions across both SLICEM orientations")


if __name__ == "__main__":
    main()
