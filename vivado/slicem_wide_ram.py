#!/usr/bin/env python3
"""Measure wide SLICEM RAM write-address controls and verify full INIT images."""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
from random import Random

from prjxray.db import Database

from compare_fasm_replay import position, route_counts
from lut_bank import BELS, PART, digest, physical_sites
from slicem_storage_bank import lut_positions, mode_positions
from verify_lut_sweep import decode_bits
from verify_ram_reference import compact_masks
import xc7target


WIDTHS = (64, 128, 256)
FLAGS = (("WA7USED", 128), ("WA8USED", 256))
TOOL = {"part": PART, "vivado": "2026.2", "vivado_build": "6713330"}


def json_text(obj):
    return json.dumps(obj, indent=2, sort_keys=True) + "\n"


def site_rows(db, inventory):
    grid = db.grid()
    return [row for row in physical_sites(db, inventory)
            if grid.gridinfo_at_tilename(row[1]).sites[row[0]] == "SLICEM"]


def controls(grid, tile):
    info = grid.gridinfo_at_tilename(tile)
    mapper = grid.get_tile_segbits_at_tilename(tile)
    result = []
    for flag, width in FLAGS:
        (_, bit), = mapper.feature_to_bits(info.bits, f"{info.tile_type}.SLICEM_X0.{flag}")
        if not bit.isset:
            raise ValueError(f"Unexpected polarity for {tile} {flag}")
        result.append(((f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32), width))
    return result


def ram_source(rows, pilot_words=None):
    last = len(rows) - 1
    source = [
        "module slicem_wide_ram(input wire clk, input wire switch0, input wire switch1, output wire led);",
        "    reg [7:0] address = 8'hC3;",
        "    always @(posedge clk) address <= {address[6:0], address[7] ^ address[5] ^ switch0};",
        f"    wire [{last}:0] contents;",
        "    assign led = ^contents;",
    ]
    for index, row in enumerate(rows):
        cell, site, width = (row[name] for name in ("cell", "site", "width"))
        ports = ([".A(address)"] if width == 256 else
                 [f".A{bit}(address[{bit}])" for bit in range(width.bit_length() - 1)])
        ports += [".D(address[0])", ".WCLK(clk)", ".WE(switch1)", f".O(contents[{index}])"]
        word = pilot_words[index] if pilot_words is not None else 0
        source += [
            f'    (* DONT_TOUCH = "TRUE", LOC = "{site}" *)',
            f"    RAM{width}X1S #(.INIT({width}'h{word:0{width // 4}X})) {cell} ({', '.join(ports)});",
        ]
    return "\n".join([*source, "endmodule", ""])


def pilot_plan(db, sites, rotation):
    grid = db.grid()
    random = Random(118780 + rotation)
    widths = WIDTHS[rotation:] + WIDTHS[:rotation]
    rows = []
    words = []
    for kind in ("CLBLM_L", "CLBLM_R"):
        selected = [row for row in sites if row[2:] == (kind, 1)][:3]
        for (site, tile, _, _), width in zip(selected, widths, strict=True):
            value = random.getrandbits(width)
            rows.append({
                "cell": f"bank_{len(rows)}", "site": site, "tile": tile, "width": width,
                "init": f"{value:0{width // 4}x}",
                "expected": {position(coord): int(width >= threshold) for coord, threshold in controls(grid, tile)},
            })
            words.append(value)
    return {"predictions.json": json_text(rows), "wide.v": ram_source(rows, words)}


def write_files(run, files):
    run.mkdir()
    for name, data in files.items():
        (run / name).write_text(data)


def check_files(run, files):
    for name, expected in files.items():
        if (run / name).read_text() != expected:
            raise ValueError(f"{run / name} differs from the recorded prediction")


def read_stream(openxc7, part, stream):
    return decode_bits(openxc7 / "bin/bitread", part, stream)


def checked_bits(bits, expected, context):
    wrong = [position(coord) for coord, value in expected.items() if (coord in bits) != bool(value)]
    if wrong:
        raise ValueError(f"{context} differs at {len(wrong)} positions, first {wrong[0]}")


def pilot_model(db, sites, lut, openxc7, part, pilots):
    grid = db.grid()
    model = {}
    evidence = []
    coverage = defaultdict(set)
    for rotation, directory in enumerate(pilots):
        files = pilot_plan(db, sites, rotation)
        check_files(directory, files)
        bits = read_stream(openxc7, part, directory / "reference.bit")
        for row in json.loads(files["predictions.json"]):
            site, tile, width = (row[name] for name in ("site", "tile", "width"))
            expected = {coord: int(width >= threshold) for coord, threshold in controls(grid, tile)}
            checked_bits(bits, expected, f"{directory.name}/{site}")
            coverage[site].add(width)
            cells = {bel: (site, tile, "ram64", bel) for bel in BELS}
            word = int(row["init"], 16)
            logical = [word >> (64 * index) & ((1 << 64) - 1) for index in range(width // 64)]
            physical = {}
            for bel, coords in lut_positions(db, lut, cells).items():
                observed = sum(1 << index for index, coord in enumerate(coords) if coord in bits)
                ram, srl, small = mode_positions(db, {bel: cells[bel]})
                if srl in bits or small in bits:
                    raise ValueError(f"Unexpected storage mode at {site}/{bel}")
                if ram in bits:
                    if observed not in logical:
                        raise ValueError(f"No logical INIT word matches {site}/{bel}")
                    physical[bel] = logical.index(observed)
            if sorted(physical.values()) != list(range(width // 64)):
                raise ValueError(f"Did not recover each logical INIT word at {site}")
            ordered = sorted(physical, key=physical.__getitem__)
            if model.setdefault(str(width), ordered) != ordered:
                raise ValueError(f"The physical RAM{width} mapping varies at {site}")
        evidence.append({
            "rotation": rotation, "route_counts": route_counts(directory / "route-status.rpt"),
            "sha256": {name: digest(directory / name) for name in (*files, "reference.bit", "reference.dcp")},
        })
    if any(widths != set(WIDTHS) for widths in coverage.values()):
        raise ValueError("The pilot did not cover all three RAM widths at each placement")
    tiles = {site: tile for site, tile, _, _ in sites}
    coords = {coord for site in coverage for coord, _ in controls(grid, tiles[site])}
    return {
        **TOOL, "status": "controlled-slicem-wide-ram-extracted",
        "scope": "WA7USED and WA8USED in the three single-port 64-bit-subword RAM modes",
        "logical_subwords_to_bels": model,
        "legal_widths": list(WIDTHS), "sites": sorted(coverage), "positions": len(coords),
        "controlled_frame_masks": compact_masks(coords), "profiles": evidence,
    }


def transfer_files(db, sites, model, profile, batch, size):
    grid = db.grid()
    selected = sites[(batch - 1) * size:batch * size]
    if not selected:
        raise ValueError("No SLICEM sites in the requested batch")
    rows = [{"cell": f"bank_{i:04d}", "site": site, "tile": tile, "width": WIDTHS[(i + profile) % 3]}
            for i, (site, tile, _, _) in enumerate(selected)]
    widths = {row["tile"]: row["width"] for row in rows}
    flag_values = {coord: int(widths.get(tile, 0) >= threshold)
                   for _, tile, _, _ in sites for coord, threshold in controls(grid, tile)}
    if len(flag_values) != 2 * len(sites):
        raise ValueError("Physical write-address coordinates overlap")
    cells = {f"{row['cell']}/{bel}": (row["site"], row["tile"], "ram64", bel)
             for row in rows for bel in BELS}
    storage = {}
    logic = {}
    for row in rows:
        for bel in BELS:
            name = f"{row['cell']}/{bel}"
            if bel in model["logical_subwords_to_bels"][str(row["width"])]:
                storage[name] = cells[name]
            else:
                logic[name] = (*cells[name][:2], "logic", bel)
    random = Random(75463 + 10 * batch + profile)
    cases = {
        "ones": {width: (1 << width) - 1 for width in WIDTHS},
        "held_out": {width: random.getrandbits(width) for width in WIDTHS},
    }
    files = {
        "wide.v": ram_source(rows),
        "sites.json": json_text(rows),
        "flags.json": json_text({position(coord): value for coord, value in flag_values.items()}),
        "modes.json": json_text({position(coord): value
                                 for coord, value in mode_positions(db, {**storage, **logic}).items()}),
        "cases.tsv": "case\twidth\tinit\n" + "".join(
            f"{case}\t{width}\t{width}'h{value:0{width // 4}X}\n"
            for case, words in cases.items() for width, value in words.items()),
    }
    return rows, flag_values, storage, logic, cases, files


def verify_transfer(db, lut, profile, batch, model, openxc7, part, run, plan):
    rows, flags, storage, logic, cases, files = plan
    check_files(run, files)
    with (run / "actual.tsv").open() as source:
        actual = sorted((entry["cell"], int(entry["width"]))
                        for entry in csv.DictReader(source, delimiter="\t"))
    if actual != sorted((row["cell"], row["width"]) for row in rows):
        raise ValueError("The physical RAM macro roster differs from the planned bank")
    modes = mode_positions(db, {**storage, **logic})
    geometry = lut_positions(db, lut, storage)
    baseline = read_stream(openxc7, part, run / "reference.bit")
    checked_bits(baseline, flags, "baseline write-address controls")
    checked_bits(baseline, modes, "baseline storage modes")
    if any(coord in baseline for coords in geometry.values() for coord in coords):
        raise ValueError("A planned wide RAM subword has nonzero baseline INIT")
    for case, widths in cases.items():
        expect = set()
        for row in rows:
            width = row["width"]
            for chunk, bel in enumerate(model["logical_subwords_to_bels"][str(width)]):
                data = widths[width] >> (64 * chunk)
                expect.update(coord for bit, coord in enumerate(geometry[f"{row['cell']}/{bel}"])
                              if data & (1 << bit))
        observed = read_stream(openxc7, part, run / f"{case}.bit")
        delta = (baseline ^ observed) ^ expect
        if delta:
            raise ValueError(f"{case} whole-frame prediction differs at {len(delta)} positions, "
                             f"first {position(min(delta))}")
    return {
        **TOOL, "status": "slicem-wide-ram-profile-verified",
        "scope": "Absolute write-address and RAM modes, and whole decoded INIT frame images",
        "profile": profile, "batch": batch, "sites": len(rows), "device_flags_checked": len(flags),
        "scope_flags_checked": 2 * len(rows), "ram_lut_count": len(storage),
        "width_site_counts": {width: sum(row["width"] == width for row in rows) for width in WIDTHS},
        "exact_init_frame_matches": list(cases),
        "route_counts": route_counts(run / "route-status.rpt"),
        "inputs_sha256": {name: digest(run / name) for name in (*files, "actual.tsv")},
        "outputs_sha256": {name: digest(run / name)
                           for name in ("reference.dcp", "reference.bit", *[f"{case}.bit" for case in cases])},
    }


def summarize_transfers(db, sites, root, model, model_sha, batch_size):
    grid = db.grid()
    by_site = {site: tile for site, tile, _, _ in sites}
    widths_by_site = defaultdict(set)
    covered = set()
    profiles = {}
    for profile in range(len(WIDTHS)):
        for start in range(0, len(sites), batch_size):
            batch = start // batch_size + 1
            run = root / f"profile{profile}-batch{batch}"
            report_path = run / "verification.json"
            report = json.loads(report_path.read_text())
            if (report["status"] != "slicem-wide-ram-profile-verified"
                    or (report["profile"], report["batch"], report["batch_size"]) != (profile, batch, batch_size)
                    or report["model_sha256"] != model_sha
                    or report["exact_init_frame_matches"] != ["ones", "held_out"]):
                raise ValueError(f"Missing complete wide RAM verification for {run}")
            for hashes in (report["inputs_sha256"], report["outputs_sha256"]):
                if any(digest(run / name) != hashed for name, hashed in hashes.items()):
                    raise ValueError(f"Wide RAM evidence changed for {run}")
            plan = json.loads((run / "sites.json").read_text())
            expected = sites[start:start + batch_size]
            if ([(row["site"], row["tile"]) for row in plan] != [(site, tile) for site, tile, _, _ in expected]
                    or report["sites"] != len(expected) or report["scope_flags_checked"] != 2 * len(expected)
                    or report["device_flags_checked"] != 2 * len(sites)):
                raise ValueError(f"Incomplete site or frame scope for {run}")
            for row in plan:
                site, width = row["site"], row["width"]
                if width in widths_by_site[site]:
                    raise ValueError(f"Duplicate RAM{width} at {site}")
                widths_by_site[site].add(width)
                covered.update(coord for coord, _ in controls(grid, by_site[site]))
            profiles[run.name] = {
                "verification_sha256": digest(report_path), "sites": report["sites"],
                "bitstreams_sha256": {name: sha for name, sha in report["outputs_sha256"].items()
                                     if name.endswith(".bit")},
                "width_site_counts": report["width_site_counts"], "route_counts": report["route_counts"],
                "exact_init_frame_matches": report["exact_init_frame_matches"],
            }
    if (widths_by_site.keys() != by_site.keys() or any(widths != set(WIDTHS) for widths in widths_by_site.values())
            or len(covered) != 2 * len(sites) or model["legal_widths"] != list(WIDTHS)):
        raise ValueError("Missing a legal wide RAM state or a complete write-address mask")
    return {
        **TOOL, "status": "controlled-slicem-wide-ram-transferred",
        "scope": "Both write-address controls at every Vivado-visible SLICEM in all three single-port RAM widths",
        "legal_widths": list(WIDTHS), "sites": len(sites), "positions": len(covered),
        "model_sha256": model_sha, "controlled_frame_masks": compact_masks(covered),
        "verified_profiles": profiles,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("pilot", "calibrate", "prepare", "verify", "summarize"))
    parser.add_argument("inventory", type=Path)
    parser.add_argument("lut_model", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--profile", type=int, choices=(0, 1, 2), default=0)
    parser.add_argument("--pilot-runs", type=Path, nargs=3)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--batch", type=int, default=1)
    parser.add_argument("--batch-size", type=int, default=1200)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    db = Database(str(part.parent.parent), PART)
    sites = site_rows(db, args.inventory)
    lut = json.loads(args.lut_model.read_text())
    if lut["part"] != PART or lut["status"] != "lut-init-bank-extracted":
        raise ValueError("Expected the verified LUT6 geometry")
    dependencies = {
        "site_inventory_sha256": digest(args.inventory), "lut_model_sha256": digest(args.lut_model),
        "part_yaml_sha256": digest(part), "driver_sha256": digest(Path(__file__).with_suffix(".tcl")),
    }
    if args.phase == "pilot":
        write_files(args.run, pilot_plan(db, sites, args.profile))
        return
    if args.phase == "calibrate":
        if not args.pilot_runs:
            parser.error("calibration requires the three pilot runs, in rotation order")
        data = pilot_model(db, sites, lut, args.openxc7, part, args.pilot_runs)
        args.run.write_text(json_text({**data, **dependencies}))
        print(f"Verified both states of {data['positions']} pilot write-address positions")
        return
    if args.model is None or args.batch < 1 or args.batch_size < 3:
        parser.error("a transfer needs a model, positive batch index, and at least three sites")
    model = json.loads(args.model.read_text())
    if model["part"] != PART or model["status"] != "controlled-slicem-wide-ram-extracted":
        raise ValueError("Expected the verified wide RAM model")
    if any(model[name] != value for name, value in dependencies.items()):
        raise ValueError("The transfer environment differs from the pilot")
    model_sha = digest(args.model)
    if args.phase == "summarize":
        if args.output is None:
            parser.error("summarize requires an output record path")
        report = summarize_transfers(db, sites, args.run, model, model_sha, args.batch_size)
        args.output.write_text(json_text({**report, **dependencies}))
        print(f"Verified {report['positions']} write-address controls in all three widths at {report['sites']} sites")
        return
    experiment = {
        **TOOL, **dependencies, "model_sha256": model_sha,
        "profile": args.profile, "batch": args.batch, "batch_size": args.batch_size,
    }
    plan = transfer_files(db, sites, model, args.profile, args.batch, args.batch_size)
    plan[-1]["experiment.json"] = json_text(experiment)
    if args.phase == "prepare":
        write_files(args.run, plan[-1])
        print(f"Prepared wide RAM profile {args.profile} at {len(plan[0])} SLICEM sites")
        return
    report = verify_transfer(db, lut, args.profile, args.batch, model, args.openxc7, part, args.run, plan)
    (args.run / "verification.json").write_text(json_text({**experiment, **report}))
    print(f"Verified wide RAM profile at {report['sites']} sites and both complete INIT frame images")


if __name__ == "__main__":
    main()
