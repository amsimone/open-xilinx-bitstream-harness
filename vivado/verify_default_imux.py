#!/usr/bin/env python3
"""Verify implicit constant-high routes without attributing configuration bits to them."""

import argparse
from collections import defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path

from prjxray.db import Database

from compare_fasm_replay import route_counts
from imux_local import tile_connections
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


COLUMNS = ("label", "tile", "site", "bel", "init", "imuxes")


def physical_inputs(root, grid, tile):
    side = grid.gridinfo_at_tilename(tile).tile_type[-1]
    clb_kind = f"CLBLL_{side}"
    clb = f"{clb_kind}_{tile.split('_', 2)[2]}"
    sites = sorted(grid.gridinfo_at_tilename(clb).sites,
                   key=lambda site: int(site.split("_X")[1].split("Y")[0]))
    pins, fixed = tile_connections(root, clb_kind)
    inputs = {}
    for name, wire in fixed.items():
        if name not in pins or not wire.startswith("CLBLL_IMUX"):
            continue
        slot, pin = pins[name]
        mux = f"IMUX{'_L' if side == 'L' else ''}{wire.removeprefix('CLBLL_IMUX')}"
        inputs[sites[slot], pin] = mux
    return clb, sites, inputs


def prepare(root, grid, path, tiles):
    with path.open("x", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(COLUMNS)
        for row, tile in enumerate(tiles):
            _, sites, muxes = physical_inputs(root, grid, tile)
            for site in sites:
                for letter in "ABCD":
                    identity = f"{site}_{letter}"
                    init = sha256(identity.encode()).hexdigest()[:16]
                    mappings = ",".join(muxes[site, f"{letter}{index}"] for index in range(1, 7))
                    writer.writerow((f"tie_{row}_{identity}", tile, site, f"{letter}6LUT", init, mappings))


def prediction(grid, root, table, baseline):
    fields, implicit = {}, defaultdict(set)
    with table.open() as stream:
        rows = csv.DictReader(stream, delimiter="\t")
        if tuple(rows.fieldnames) != COLUMNS:
            raise ValueError("Unexpected constant fixture table")
        for row in rows:
            tile, site, letter = row["tile"], row["site"], row["bel"][0]
            clb, sites, inputs = physical_inputs(root, grid, tile)
            want = [inputs[site, f"{letter}{index}"] for index in range(1, 7)]
            if want != row["imuxes"].split(",") or set(want) & implicit[tile]:
                raise ValueError(f"Unexpected or duplicated input wiring at {row['label']}")
            implicit[tile].update(want)
            info = grid.gridinfo_at_tilename(clb)
            mapper = grid.get_tile_segbits_at_tilename(clb)
            value = int(row["init"], 16)
            for index in range(64):
                feature = f"{info.tile_type}.SLICEL_X{sites.index(site)}.{letter}LUT.INIT[{index:02d}]"
                (_, bit), = mapper.feature_to_bits(info.bits, feature)
                coord = f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32
                if coord in fields:
                    raise ValueError(f"Overlapping LUT configuration at {site}.{letter}")
                fields[coord] = bool(value & (1 << index)) == bit.isset
    if not implicit or any(len(muxes) != 48 for muxes in implicit.values()):
        raise ValueError("Expected complete sets of 48 default IMUX choices")
    delta = {coord: int(value) for coord, value in fields.items() if (coord in baseline) != value}
    choices = [{"tile": tile, "feature": f"{tile.split('_X')[0]}.{mux}.VCC_WIRE"}
               for tile, muxes in sorted(implicit.items()) for mux in sorted(muxes)]
    return delta, choices


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "predict", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--tiles", nargs="+")
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    grid = Database(str(root), PART).grid()
    table = args.run / "choices.tsv"
    if args.phase == "prepare":
        if not args.tiles or len(set(args.tiles)) != len(args.tiles):
            parser.error("prepare requires distinct target tiles")
        args.run.mkdir(parents=True, exist_ok=True)
        prepare(root, grid, table, args.tiles)
        return
    if args.reference is None:
        parser.error("predict and verify require the original routed reference bitstream")
    baseline = read_stream(args.openxc7, part, args.reference)
    delta, choices = prediction(grid, root, table, baseline)
    plan = {**TOOL, "part_yaml_sha256": digest(part), "changed_positions": to_absolute(delta),
            "fixture_sha256": digest(table), "original_bitstream_sha256": digest(args.reference),
            "implicit_mux_choices": choices}
    manifest = args.run / "default-imux-predictions.json"
    if args.phase == "predict":
        with manifest.open("x") as stream:
            stream.write(json_text(plan))
        return
    if json.loads(manifest.read_text()) != plan:
        raise ValueError("Default IMUX fixture or predictions changed after preparation")
    target = args.run / "baseline.bit"
    if changes(baseline, read_stream(args.openxc7, part, target)) != delta:
        raise ValueError("The complete frame delta differs from the LUT INIT prediction")
    report = args.run / "active-pips.tsv"
    with report.open() as stream:
        observed = {row["pip"] for row in csv.DictReader(stream, delimiter="\t") if row["route_status"] == "ROUTED"}
    for row in choices:
        kind, sink, source = row["feature"].split(".")
        expected = f"{row['tile']}/{kind}.{source}->>{sink}"
        if expected not in observed:
            raise ValueError(f"Missing {expected} from the routed constant net")
    route_counts(args.run / "route-status.rpt")
    result = {**plan, "status": "controlled-routing-implicit-verified", "verification": "exact-decoded-frame-data-match",
              "scope": "Default IMUX VCC routes and separately attributed LUT initialization positions",
              "positions": len(delta), "controlled_frame_masks": compact_masks(delta),
              "bitstream_sha256": digest(target), "prediction_sha256": digest(manifest),
              "native_pips_sha256": digest(report)}
    output = args.run / "default-imux-verification.json"
    output.write_text(json_text(result))
    print(f"Verified {len(choices)} implicit input choices and {len(delta)} LUT INIT changes")


if __name__ == "__main__":
    main()
