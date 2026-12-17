#!/usr/bin/env python3
"""Correlate SLICEM WEMUX.CE frame bits with placed site routing."""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path

from prjxray.db import Database

from compare_fasm_replay import position, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import site_rows
from verify_lut_sweep import decode_bits
from verify_ram_reference import compact_masks
import xc7target


def write_enable_positions(db, inventory):
    grid = db.grid()
    positions = {}
    for site, tile, kind, _ in site_rows(db, inventory):
        info = grid.gridinfo_at_tilename(tile)
        mapper = grid.get_tile_segbits_at_tilename(tile)
        (_, bit), = mapper.feature_to_bits(info.bits, f"{kind}.SLICEM_X0.WEMUX.CE")
        if not bit.isset:
            raise ValueError(f"Unexpected WEMUX polarity at {site}")
        positions[site] = f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32
    if len(positions) != len(set(positions.values())):
        raise ValueError("SLICEM write-enable positions overlap")
    return positions


def pilot_routes(placed, pips, bits, positions):
    with placed.open() as source:
        primitives = {row["site"]: row["ref"] for row in csv.DictReader(source, delimiter="\t")}
    with pips.open() as source:
        selections = defaultdict(dict)
        for row in csv.DictReader(source, delimiter="\t"):
            site = row["site"]
            fields = row["properties"].split()
            properties = dict(zip(fields[::2], fields[1::2], strict=True))
            origin = properties["FROM_PIN"]
            if (row["primitive"] != primitives.get(site) or row["site_pip"] != f"{site}/WEMUX:{origin}"
                    or properties["TO_PIN"] != "OUT" or origin in selections[site]):
                raise ValueError(f"Unexpected WEMUX site-pip evidence at {site}")
            selections[site][origin] = int(properties["IS_USED"])
    if selections.keys() != primitives.keys():
        raise ValueError("Site-pip evidence is missing a storage pilot site")
    result = {}
    for site, routes in selections.items():
        selected_ce = int(primitives[site] != "LUT6")
        if routes != {"CE": selected_ce, "WE": 0} or (positions[site] in bits) != bool(selected_ce):
            raise ValueError(f"WEMUX site routing and configuration differ at {site}")
        result[site] = {
            "primitive": primitives[site], "position": position(positions[site]),
            "selected_input": "CE" if selected_ce else None,
        }
    return result


def check_bank(positions, bitread, part, run, accepted, mode):
    data = json.loads(accepted.read_text())
    stream = run / "held_out.bit"
    if data["part"] != PART or data["bitstreams_sha256"]["held_out"] != digest(stream):
        raise ValueError(f"The held-out bitstream differs from {accepted}")
    if mode == "logic":
        placements = run / "placements.tsv"
        if data["status"] != "lut-init-bank-verified" or data["placements_sha256"] != digest(placements):
            raise ValueError(f"The routed LUT bank differs from {accepted}")
        with placements.open() as source:
            sites = {row["site"] for row in csv.DictReader(source, delimiter="\t")} & positions.keys()
    else:
        if data["status"] != "controlled-slicem-storage-transferred" or data["mode"] != mode:
            raise ValueError(f"The storage bank differs from {accepted}")
        sites = set(data["sites"])
    bits = decode_bits(bitread, part, stream)
    selected_ce = mode != "logic"
    mismatch = [site for site in sites if (positions[site] in bits) != selected_ce]
    if mismatch:
        raise ValueError(f"{mode} WEMUX.CE differs at {len(mismatch)} sites, first {mismatch[0]}")
    return sites, {
        "sites": len(sites), "definition_sha256": digest(accepted),
        "bitstream_sha256": digest(stream), "selected_ce": selected_ce,
    }


def alternate_routes(positions, bitread, part, run):
    for local, recorded in (("slicem_write_enable_probe.v", "probe.v"), ("slicem_write_enable_probe.tcl", "run.tcl")):
        if digest(Path(__file__).with_name(local)) != digest(run / recorded):
            raise ValueError(f"The write-enable test differs from {local}")
    sites = (run / "sites.txt").read_text().splitlines()
    if len(sites) != 4 or len(set(sites)) != 4:
        raise ValueError("Expected two shared-enable and two independent-enable placements")
    observed = defaultdict(dict)
    with (run / "actual.tsv").open() as source:
        for row in csv.DictReader(source, delimiter="\t"):
            observed[row["site"]][row["from_pin"]] = int(row["used"])
    if observed.keys() != set(sites):
        raise ValueError("Missing an independently routed WEMUX placement")
    bits = decode_bits(bitread, part, run / "reference.bit")
    results = {}
    for index, site in enumerate(sites):
        shared = index % 2 == 0
        if observed[site] != {"CE": int(shared), "WE": int(not shared)} or (positions[site] in bits) != shared:
            raise ValueError(f"The dedicated write-enable test differs from the planned routing at {site}")
        results[site] = {"shared_enable": shared, "selected_input": "CE" if shared else "WE",
                         "position": position(positions[site]), "value": int(shared)}
    return {
        "scope": "Separate RAM and flip-flop enables exercise the dedicated WE input",
        "measurements": results, "route_counts": route_counts(run / "route-status.rpt"),
        "sha256": {name: digest(run / name) for name in ("probe.v", "run.tcl", "sites.txt", "actual.tsv",
                                                        "reference.bit", "reference.dcp")},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("definitions", type=Path)
    parser.add_argument("lut_runs", type=Path)
    parser.add_argument("ram32_runs", type=Path)
    parser.add_argument("srl32_runs", type=Path)
    parser.add_argument("pilot", type=Path)
    parser.add_argument("site_pips", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--alternate", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    bitread = args.openxc7 / "bin/bitread"
    positions = write_enable_positions(Database(str(part.parent.parent), PART), args.inventory)
    calibration_path = args.definitions / "basys3-slicem-storage-model.json"
    calibration = json.loads(calibration_path.read_text())
    placed = args.pilot / "actual.tsv"
    bitstream = args.pilot / "reference.bit"
    checkpoint = args.pilot / "reference.dcp"
    if (calibration["status"] != "controlled-slicem-storage-extracted"
            or calibration["evidence_sha256"]["actual.tsv"] != digest(placed)
            or calibration["bitstreams_sha256"]["reference"] != digest(bitstream)
            or calibration["checkpoint_sha256"] != digest(checkpoint)):
        raise ValueError("WEMUX site-routing evidence must use the accepted storage pilot")
    pilot = pilot_routes(placed, args.site_pips, decode_bits(bitread, part, bitstream), positions)
    evidence = {}
    for mode, root, count in (("logic", args.lut_runs, 6), ("ram32", args.ram32_runs, 3),
                               ("srl32", args.srl32_runs, 3)):
        done = set()
        for batch in range(1, count + 1):
            if mode == "logic":
                directory = f"batch{batch:02d}"
                name = f"basys3-lut6-init-transfer-{directory}.json"
            else:
                directory = f"batch{batch}"
                name = f"basys3-slicem-storage-{mode}-{directory}.json"
            sites, evidence[name] = check_bank(positions, bitread, part, root / directory,
                                               args.definitions / name, mode)
            if done & sites:
                raise ValueError(f"Repeated {mode} WEMUX coverage")
            done.update(sites)
        if done != positions.keys():
            raise ValueError(f"Incomplete {mode} WEMUX coverage")
    result = {
        "part": PART, "vivado": "2026.2", "vivado_build": "6713330",
        "status": "controlled-slicem-write-enable-verified",
        "scope": "WEMUX.CE asserted in RAM32 and SRL32 and clear in pure-LUT banks",
        "positions": len(positions), "site_inventory_sha256": digest(args.inventory),
        "controlled_frame_masks": compact_masks(set(positions.values())),
        "physical_pilot": {
            "calibration_sha256": digest(calibration_path),
            "reference_checkpoint_sha256": digest(checkpoint), "site_pips_sha256": digest(args.site_pips),
            "driver_sha256": digest(Path(__file__).with_name("slicem_write_enable_sites.tcl")),
            "measurements": pilot,
        },
        "verified_bank_evidence": evidence,
    }
    if args.alternate:
        result["alternate_selection"] = alternate_routes(positions, bitread, part, args.alternate)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(f"Verified WEMUX.CE at {len(positions)} SLICEM sites across LUT6, RAM32, and SRL32 banks")


if __name__ == "__main__":
    main()
