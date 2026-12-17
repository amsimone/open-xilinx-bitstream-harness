#!/usr/bin/env python3
"""Verify SLICEM SRLC32E input selection and INIT data."""

import argparse
from collections import defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path
from random import Random

from prjxray.db import Database

from compare_fasm_replay import position, route_counts
from lut_bank import BELS, PART, digest
from slicem_storage_bank import lut_positions, mode_positions, predicted_changes
from slicem_wide_ram import TOOL, check_files, checked_bits, json_text, read_stream, site_rows, write_files
from verify_ram_reference import compact_masks
import xc7target


LAYERS = ("D", "C", "B", "A")
INPUTS = {"A": ("BMC31", "AI"), "B": ("CMC31", "BI"), "C": ("DMC31", "CI")}
CASES = ("ones", "held_out")


def mux_positions(grid, tile):
    info = grid.gridinfo_at_tilename(tile)
    mapper = grid.get_tile_segbits_at_tilename(tile)
    positions = {}
    for bel, (_, direct) in INPUTS.items():
        _, bit = next(mapper.feature_to_bits(info.bits, f"{info.tile_type}.SLICEM_X0.{bel}LUT.DI1MUX.{direct}"))
        if not bit.isset:
            raise ValueError(f"Unexpected direct input polarity at {tile}/{bel}")
        positions[bel] = f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32
    return positions


def selected_pips(site, pattern):
    return {f"{site}/{bel}DI1MUX:{choices[int(bel in pattern)]}" for bel, choices in INPUTS.items()}


def source_text(plans, *, observe_all):
    count = 4 * len(plans)
    lines = [
        "module slicem_srl_cascade(input wire clk, input wire switch0, input wire switch1, output wire led);",
        "    reg [4:0] address = 5'h13;",
        "    always @(posedge clk) address <= {address[3:0], address[4] ^ address[2] ^ switch0};",
        f"    wire [{count - 1}:0] tail;",
    ]
    lines += ([f"    wire [{count - 1}:0] sample;", "    assign led = ^sample;"] if observe_all
              else ["    wire first;", "    assign led = first ^ switch1;"])
    for index, (site, _, pattern) in enumerate(plans):
        for offset, bel in enumerate(LAYERS):
            number = 4 * index + offset
            path = f"address[{offset}]" if bel == "D" or bel in pattern else f"tail[{number - 1}]"
            output = f"sample[{number}]" if observe_all else ("first" if number == 3 else "")
            lines += [
                f'    (* LOC = "{site}", BEL = "{bel}6LUT", DONT_TOUCH = "TRUE" *)',
                f"    SRLC32E #(.INIT(32'h00000000)) srl_{bel}_{index:04d} "
                f"(.CLK(clk), .CE(switch1), .D({path}), .A(address), .Q({output}), .Q31(tail[{number}]));",
            ]
    return "\n".join([*lines, "endmodule", ""])


def plan_files(db, plans, cases, observe_all=False):
    grid = db.grid()
    muxes = {coord: int(bel in direct) for _, tile, direct in plans
             for bel, coord in mux_positions(grid, tile).items()}
    cells = {f"srl_{letter}_{index:04d}": (site, tile, "srl32", f"{letter}6LUT")
             for index, (site, tile, _) in enumerate(plans) for letter in LAYERS}
    files = {
        "cascade.v": source_text(plans, observe_all=observe_all),
        "sites.txt": "".join(f"{site}\n" for site, _, _ in plans),
        "plan.json": json_text([{"site": site, "tile": tile, "fabric_inputs": pattern}
                               for site, tile, pattern in plans]),
        "mux-predictions.json": json_text({position(coord): value for coord, value in muxes.items()}),
    }
    if cases:
        files["cases.tsv"] = "case\tbel\tinit\n" + "".join(
            f"{case}\t{bel}\t32'h{value:08X}\n" for case, words in cases.items() for bel, value in words.items())
    return cells, muxes, files


def check_routes(run, plans, cells):
    expected = set().union(*(selected_pips(site, pattern) for site, _, pattern in plans))
    actual = set((run / "site-pips.txt").read_text().splitlines())
    if actual != expected:
        differences = sorted(actual ^ expected)
        raise ValueError(f"Unexpected DI1 path selection in {run}, first difference {differences[0]}")
    with (run / "actual.tsv").open() as source:
        rows = list(csv.DictReader(source, delimiter="\t"))
    placed = {row["cell"]: (row["site"], row["bel"]) for row in rows}
    planned = {name: (site, f"SLICEM.{bel}") for name, (site, _, _, bel) in cells.items()}
    if len(rows) != len(cells) or placed != planned:
        raise ValueError(f"An SRL moved from the planned BEL in {run}")
    return route_counts(run / "route-status.rpt")


def pilot_files(db, sites):
    grid = db.grid()
    source = [
        "module slicem_srl_cascade(input wire clk, input wire switch0, input wire switch1, output wire led);",
        "    reg [4:0] address = 5'h13;",
        "    always @(posedge clk) address <= {address[3:0], address[4] ^ address[2] ^ switch0};",
        "    wire [15:0] sample, tail;",
        "    assign led = ^sample;",
    ]
    plans = []
    for kind in ("CLBLM_L", "CLBLM_R"):
        pair = [row for row in sites if row[2:] == (kind, 1)][13:15]
        for direct, (site, tile, _, _) in zip((True, False), pair, strict=True):
            for offset, bel in enumerate(LAYERS):
                index = 4 * len(plans) + offset
                data = f"address[{offset}]" if direct or offset == 0 else f"tail[{index - 1}]"
                word = 0x88e53649 ^ (0x37a6b8 * index)
                source += [
                    f'    (* LOC = "{site}", BEL = "{bel}6LUT", DONT_TOUCH = "TRUE" *)',
                    f"    SRLC32E #(.INIT(32'h{word:08X})) srl_{index} (.CLK(clk), .CE(switch1), .D({data}), "
                    f".A(address), .Q(sample[{index}]), .Q31(tail[{index}]));",
                ]
            plans.append({"site": site, "tile": tile, "direct": direct, "expected": {
                f"{kind}.SLICEM_X0.{bel}LUT.DI1MUX.{INPUTS[bel][1]}": {
                    "position": position(coord), "value": int(direct),
                } for bel, coord in mux_positions(grid, tile).items()
            }})
    return {
        "cascade.v": "\n".join([*source, "endmodule", ""]),
        "predictions.json": json_text(plans),
        "sites.txt": "".join(f"{plan['site']}\n" for plan in plans),
    }


def calibrate(db, sites, openxc7, part, run):
    grid = db.grid()
    files = pilot_files(db, sites)
    check_files(run, files)
    bits = read_stream(openxc7, part, run / "reference.bit")
    printable = {position(coord) for coord in bits}
    placed_paths = defaultdict(set)
    with (run / "site-pips.tsv").open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            if int(row["is_used"]):
                placed_paths[row["site"]].add(row["pip"])
    checked = {}
    groups = defaultdict(set)
    observed = []
    for row in json.loads(files["predictions.json"]):
        site, tile = row["site"], row["tile"]
        pattern = "ABC" if row["direct"] else ""
        if placed_paths[site] != selected_pips(site, pattern):
            raise ValueError(f"The pilot did not establish the physical cascade route at {site}")
        groups[grid.gridinfo_at_tilename(tile).tile_type].add(row["direct"])
        checked.update({coord: int(bel in pattern) for bel, coord in mux_positions(grid, tile).items()})
        observed.append({**row, "values": {name: int(evidence["position"] in printable)
                                          for name, evidence in row["expected"].items()},
                         "selected_site_pips": sorted(placed_paths[site])})
    if dict(groups) != {"CLBLM_L": {False, True}, "CLBLM_R": {False, True}} or len(checked) != 12:
        raise ValueError("Both physical choices must be tested in each tile orientation")
    checked_bits(bits, checked, "cascade pilot")
    record = {
        **TOOL, "observed": observed, "position_checks": len(checked), "mismatches": [],
        "route_counts": route_counts(run / "route-status.rpt"),
        "sha256": {name: digest(run / name) for name in ("cascade.v", "predictions.json", "site-pips.tsv",
                                                        "reference.bit", "reference.dcp")},
    }
    return {
        **TOOL, "status": "controlled-slicem-cascade-extracted",
        "scope": "Dedicated MC31 and corresponding local fabric input for each A, B, and C SRL",
        "switch_choices": {bel: {"clear": routes[0], "set": routes[1]} for bel, routes in INPUTS.items()},
        "positions": len(checked), "controlled_frame_masks": compact_masks(set(checked)),
        "pilot": record, "pilot_sha256": sha256(json_text(record).encode()).hexdigest(),
    }


def combination_plans(sites):
    grouped = defaultdict(list)
    for site, tile, family, row in sites:
        grouped[family, row].append((site, tile))
    plans = []
    for key, resources in sorted(grouped.items()):
        if len(resources) < 48:
            raise ValueError(f"Insufficient independent SLICEM sites in {key}")
        for code, (site, tile) in enumerate(resources[32:48]):
            direct = "".join(bel for index, bel in enumerate(INPUTS) if code % 8 & (1 << index))
            plans.append((site, tile, direct))
    return plans


def verify_combinations(plans, cells, muxes, files, openxc7, part, run):
    check_files(run, files)
    routes = check_routes(run, plans, cells)
    checked_bits(read_stream(openxc7, part, run / "reference.bit"), muxes, "mixed SRL routing")
    return {
        **TOOL, "status": "all-mixed-srl-cascade-combinations-verified",
        "scope": "All eight local fabric and dedicated SRL input combinations in each tile orientation and configuration row",
        "positions": len(muxes), "sites": len(plans), "declared_combinations_per_group": 8,
        "route_counts": routes,
        "sha256": {name: digest(run / name) for name in (*files, "actual.tsv", "site-pips.txt", "reference.bit",
                                                        "reference.dcp")},
    }


def verify_bank(db, lut, storage, plans, cells, muxes, cases, files, openxc7, part, run, direct, direct_record):
    check_files(run, files)
    routes = check_routes(run, plans, cells)
    direct_data = json.loads(direct_record.read_text())
    direct_bit = direct / "held_out.bit"
    if (direct_data["part"] != PART or direct_data["mode"] != "srl32"
            or direct_data["status"] != "controlled-slicem-storage-transferred"
            or set(direct_data["sites"]) != {site for site, _, _ in plans}
            or direct_data["bitstreams_sha256"]["held_out"] != digest(direct_bit)):
        raise ValueError("The accepted direct-input SRL bank differs from this transfer")
    checked_bits(read_stream(openxc7, part, direct_bit), dict.fromkeys(muxes, 1), "direct-input bank")
    baseline = read_stream(openxc7, part, run / "reference.bit")
    checked_bits(baseline, muxes, "dedicated cascade bank")
    checked_bits(baseline, mode_positions(db, cells), "dedicated cascade SRL modes")
    geometry = lut_positions(db, lut, cells)
    if any(coord in baseline for coords in geometry.values() for coord in coords):
        raise ValueError("Nonzero INIT in a zero-initialized cascade")
    for case, words in cases.items():
        settings = {name: words[bel[0]] for name, (_, _, _, bel) in cells.items()}
        expected = {geometry[name][index]: value
                    for name, changes in predicted_changes(cells, settings, storage["templates"]).items()
                    for index, value in changes}
        observed = read_stream(openxc7, part, run / f"{case}.bit")
        delta = (baseline ^ observed) ^ expected.keys()
        if delta or any((coord in observed) != bool(value) for coord, value in expected.items()):
            raise ValueError(f"The {case} complete cascade frame data differs from its INIT prediction")
    return {
        **TOOL, "status": "controlled-slicem-cascade-transferred",
        "scope": "Both DI1MUX choices at A, B, and C, with complete frame INIT verification for the cascade",
        "sites": sorted(site for site, _, _ in plans), "positions": len(muxes),
        "controlled_frame_masks": compact_masks(set(muxes)), "exact_init_frame_matches": list(cases),
        "route_counts": routes,
        "direct_record_sha256": digest(direct_record), "direct_stream_sha256": digest(direct_bit),
        "evidence_sha256": {name: digest(run / name) for name in (*files, "actual.tsv", "site-pips.txt")},
        "bitstreams_sha256": {name: digest(run / name) for name in ("reference.bit", "ones.bit", "held_out.bit")},
        "checkpoint_sha256": digest(run / "reference.dcp"),
    }


def summarize(sites, run, model_sha):
    records = {}
    for batch in range(1, 4):
        path = run / f"batch{batch}" / "verification.json"
        report = json.loads(path.read_text())
        expected = sorted(site for site, _, _, _ in sites[(batch - 1) * 800:batch * 800])
        if (report["status"] != "controlled-slicem-cascade-transferred" or report["batch"] != batch
                or report["model_sha256"] != model_sha or report["sites"] != expected
                or report["positions"] != len(expected) * 3 or report["exact_init_frame_matches"] != list(CASES)):
            raise ValueError(f"Missing complete cascade verification in {path}")
        for hashes in (report["evidence_sha256"], report["bitstreams_sha256"]):
            if any(digest(path.parent / name) != value for name, value in hashes.items()):
                raise ValueError(f"An accepted cascade artifact changed in {path.parent}")
        records[f"batch{batch}"] = {
            "verification_sha256": digest(path), "site_count": len(expected), "positions": report["positions"],
            "exact_init_frame_matches": report["exact_init_frame_matches"],
            "bitstreams_sha256": report["bitstreams_sha256"],
        }
    if sum(record["site_count"] for record in records.values()) != len(sites):
        raise ValueError("The cascade banks do not exhaust the Vivado site inventory")
    mixed = run / "batchmixed" / "verification.json"
    combinations = json.loads(mixed.read_text())
    if (combinations["status"] != "all-mixed-srl-cascade-combinations-verified"
            or combinations["model_sha256"] != model_sha or combinations["sites"] != len(combination_plans(sites))):
        raise ValueError("The independent mixed cascade bank is missing or incomplete")
    if any(digest(mixed.parent / name) != value for name, value in combinations["sha256"].items()):
        raise ValueError("An accepted mixed cascade artifact changed")
    return {
        **TOOL, "status": "all-slicem-srl-cascade-sites-verified",
        "scope": "Dedicated SRL cascades and the corresponding fabric inputs across every Vivado-visible SLICEM",
        "positions": len(sites) * 3, "sites": len(sites), "model_sha256": model_sha,
        "verified_batches": records,
        "verified_mixed_combinations": {
            "verification_sha256": digest(mixed), "sites": combinations["sites"], "positions": combinations["positions"],
            "combinations_per_group": combinations["declared_combinations_per_group"],
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare-pilot", "calibrate", "prepare", "verify",
                                          "prepare-mixed", "verify-mixed", "summarize"))
    parser.add_argument("inventory", type=Path)
    parser.add_argument("lut_model", type=Path)
    parser.add_argument("storage_model", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--direct-run", type=Path)
    parser.add_argument("--direct-record", type=Path)
    parser.add_argument("--batch", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    db = Database(str(part.parent.parent), PART)
    sites = site_rows(db, args.inventory)
    dependencies = {
        "inventory_sha256": digest(args.inventory), "lut_model_sha256": digest(args.lut_model),
        "storage_model_sha256": digest(args.storage_model), "part_yaml_sha256": digest(part),
        "driver_sha256": digest(Path(__file__).with_suffix(".tcl")),
    }
    if args.phase == "prepare-pilot":
        write_files(args.run, pilot_files(db, sites))
        return
    if args.phase == "calibrate":
        if args.output is None:
            parser.error("calibrate requires an output model path")
        args.output.write_text(json_text({**calibrate(db, sites, args.openxc7, part, args.run), **dependencies}))
        print("Verified 12 physical cascade controls in the four-site pilot")
        return
    if args.model is None:
        parser.error("a verified cascade pilot model is required")
    model = json.loads(args.model.read_text())
    if (model["status"] != "controlled-slicem-cascade-extracted" or model["part"] != PART
            or any(model[name] != sha for name, sha in dependencies.items())):
        raise ValueError("The transfer inputs differ from the cascade calibration")
    model_sha = digest(args.model)
    if args.phase == "summarize":
        if args.output is None:
            parser.error("summarize requires an output record path")
        summary = summarize(sites, args.run, model_sha)
        args.output.write_text(json_text({**summary, **dependencies}))
        print(f"Verified {summary['positions']} cascade selectors at {summary['sites']} SLICEM sites")
        return
    mixed = args.phase.endswith("-mixed")
    if mixed:
        plans = combination_plans(sites)
        cases = {}
    else:
        plans = [(site, tile, "") for site, tile, _, _ in sites[(args.batch - 1) * 800:args.batch * 800]]
        if not plans:
            raise ValueError("The selected cascade bank has no SLICEM sites")
        rng = Random(104187 + args.batch)
        cases = {"ones": dict.fromkeys(LAYERS, 0xffffffff),
                 "held_out": {bel: rng.getrandbits(32) for bel in LAYERS}}
    cells, muxes, files = plan_files(db, plans, cases, observe_all=mixed)
    scope = {**TOOL, **dependencies, "model_sha256": model_sha, "batch": args.batch}
    files["experiment.json"] = json_text(scope)
    if args.phase.startswith("prepare"):
        write_files(args.run, files)
        print(f"Prepared {len(plans)} SRL cascade slices and {len(muxes)} recorded mux predictions")
        return
    if mixed:
        result = verify_combinations(plans, cells, muxes, files, args.openxc7, part, args.run)
    else:
        if args.direct_run is None or args.direct_record is None:
            parser.error("verify requires the accepted direct-input SRL bank")
        lut = json.loads(args.lut_model.read_text())
        storage = json.loads(args.storage_model.read_text())
        if (lut["status"] != "lut-init-bank-extracted" or storage["status"] != "controlled-slicem-storage-extracted"
                or lut["part"] != PART or storage["part"] != PART):
            raise ValueError("Expected verified LUT6 geometry and SRLC32E INIT templates")
        result = verify_bank(db, lut, storage, plans, cells, muxes, cases, files, args.openxc7, part, args.run,
                             args.direct_run, args.direct_record)
    (args.run / "verification.json").write_text(json_text({**scope, **result}))
    print(f"Verified {result['positions']} SRL input-select positions in {args.run}")


if __name__ == "__main__":
    main()
