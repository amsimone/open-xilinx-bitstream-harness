#!/usr/bin/env python3
"""Predict and verify full-frame changes from independent input-mux route variants."""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
import re
import subprocess

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import coordinate, position, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_directed_routes import PIP, desired_bits, pip_assignment
from verify_ram_reference import compact_masks
import xc7target


LUT_ROUTE = re.compile(r"(CLB(?:LL|LM)_(LL|L|M)_([ABCD]))([1-6])")
LUT_OUTPUT = re.compile(r"CLB(?:LL|LM)_(LL|L|M)_([ABCD])")
SLICE_TYPES = {"LL": "SLICEL_X0", "L": "SLICEL_X1", "M": "SLICEM_X0"}


def table(path):
    with path.open() as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def priority_evidence(priorities, selected):
    with priorities.open() as stream:
        field, ledger = stream.readline().rstrip("\n").split("\t")
        if field != "device_positions_sha256":
            raise ValueError("The priority table is missing its device ledger hash")
        choices = {(row["net"], row["input_wire"]) for row in csv.DictReader(stream, delimiter="\t")}
    tested = {(row["net"], PIP.fullmatch(row["selected_pip"]).group(3)) for row in selected}
    return {
        "table_sha256": digest(priorities), "device_positions_sha256": ledger,
        "mapped_candidate_choices": len(choices), "selected_mapped_choices": len(choices & tested),
    }


def snapshot(path, directed):
    actual = set(path.read_text().splitlines())
    if not directed:
        return actual, {}
    normalized = path.with_suffix(".directed.txt")
    resolved = set(normalized.read_text().splitlines())
    for old in actual - resolved:
        if "<<->>" not in old:
            raise ValueError(f"A directional PIP disappeared from {normalized}")
        left, right = old.split("<<->>")
        prefix, source = left.rsplit(".", 1)
        directions = {f"{left}->>{right}", f"{prefix}.{right}->>{source}"} & (resolved - actual)
        if len(directions) != 1:
            raise ValueError(f"No unique directed replacement for {old} in {normalized}")
        actual = (actual - {old}) | directions
    if resolved != actual:
        raise ValueError(f"The routed PIP inventory differs in {normalized}")
    return resolved, {"directed_pips_sha256": digest(normalized)}


def lut_routes(grid, pips):
    routes = {}
    assignments = {}
    for pip in sorted(pips):
        if not pip.startswith(("CLBLL_", "CLBLM_")):
            continue
        tile, kind, source, output = PIP.fullmatch(pip).groups()
        match = LUT_ROUTE.fullmatch(source)
        if match is None or output != match[1]:
            continue
        stem, slice_wire, lut, input_pin = match.groups()
        site = SLICE_TYPES[slice_wire]
        key = (f"{tile}.{site}.{lut}LUT", 0)
        if key in routes:
            raise ValueError(f"Multiple routed inputs through {key[0]}")
        uses_mux = f"{tile}/{kind}.{stem}->>{stem}MUX" in pips
        pin_mask = 1 << (int(input_pin) - 1)
        fields = [(f"{lut}LUT.INIT[{index:02d}]", bool(index & pin_mask)) for index in range(64)]
        info = grid.gridinfo_at_tilename(tile)
        mapper = grid.get_tile_segbits_at_tilename(tile)
        assignments[key] = {
            (f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32): set_bit and bit.isset
            for feature, set_bit in fields
            for _, bit in mapper.feature_to_bits(info.bits, f"{kind}.{site}.{feature}")
        }
        routes[key] = {"lut": key[0], "input_pin": int(input_pin), "uses_output_mux": uses_mux}
    return routes, assignments


def routing_assignment(grid, pip):
    key, fields = pip_assignment(grid, pip)
    if fields or not pip.startswith(("CLBLL_", "CLBLM_")):
        return key, fields
    tile, kind, source, destination = PIP.fullmatch(pip).groups()
    match = LUT_OUTPUT.fullmatch(source)
    if match is None or destination != f"{source}MUX":
        return key, fields
    slice_wire, lut = match.groups()
    name = f"{kind}.{SLICE_TYPES[slice_wire]}.{lut}OUTMUX.O6"
    info = grid.gridinfo_at_tilename(tile)
    mapper = grid.get_tile_segbits_at_tilename(tile)
    return key, {(f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32): bit.isset
                 for _, bit in mapper.feature_to_bits(info.bits, name)}


def implicit_choices(database, before, after):
    choices = set()
    for pip in before ^ after:
        if not pip.startswith(("INT_L_", "INT_R_")):
            continue
        tile, kind, source, destination = PIP.fullmatch(pip).groups()
        feature = f"{kind}.{destination}.{source}"
        mapper = database.get_tile_segbits(kind)
        if feature in mapper.ppips and feature not in mapper.segbits.get(BlockType.CLB_IO_CLK, {}):
            choices.add((tile, feature))
    return choices


def changed_fields(grid, baseline, old_pips, new_pips):
    changed = old_pips ^ new_pips
    mapped = dict(routing_assignment(grid, pip) for pip in sorted(changed))
    edited = set().union(*(item.keys() for item in mapped.values()))
    tiles = {pip.split("/", 1)[0] for pip in changed}
    prior, after = {}, {}
    for pip in old_pips | new_pips:
        if pip.split("/", 1)[0] not in tiles:
            continue
        try:
            key, values = routing_assignment(grid, pip)
        except (ValueError, KeyError):
            # Changed PIPs were mapped above. An unchanged resource has no
            # predicted effect of its own on the complete-frame comparison.
            continue
        if pip in old_pips:
            prior[key] = values
        if pip in new_pips:
            after[key] = values
    old_routes, old_assignments = lut_routes(grid, old_pips)
    new_routes, new_assignments = lut_routes(grid, new_pips)
    changed_routes = sorted(key for key in old_routes.keys() | new_routes.keys()
                            if old_routes.get(key) != new_routes.get(key))
    for key in changed_routes:
        edited.update(old_assignments.get(key, {}))
        edited.update(new_assignments.get(key, {}))
    prior.update(old_assignments)
    after.update(new_assignments)
    before = desired_bits(prior, edited)
    if any((coord in baseline) != value for coord, value in before.items()):
        raise ValueError("The baseline frame state disagrees with the active Project X-Ray PIPs")
    updated = desired_bits(after, edited)
    delta = {coord: value for coord, value in updated.items() if value != before[coord]}
    routes = {
        "before": [old_routes[key] for key in changed_routes if key in old_routes],
        "after": [new_routes[key] for key in changed_routes if key in new_routes],
    }
    return delta, routes if changed_routes else {}


def predictions(grid, baseline, source, run):
    targets = table(source / "targets.tsv")
    baseline_muxes = {row["net"]: row["mux_pip"] for row in targets}
    if len(baseline_muxes) != len(targets):
        raise ValueError("An IMUX target net is repeated")
    scopes = defaultdict(int)
    for row in targets:
        scopes[row["orientation"], int(row["row"])] += 1
    normalizer = run / "normalize-driver.tcl"
    old_pips, normalized_baseline = snapshot(run / "baseline-pips.txt", normalizer.is_file())
    if set(baseline_muxes.values()) - old_pips:
        raise ValueError("The recorded baseline mux choices are absent")
    by_case = defaultdict(list)
    used = defaultdict(set)
    for row in table(run / "selected.tsv"):
        if (baseline_muxes.get(row["net"]) != row["baseline_pip"]
                or row["selected_pip"] in used[row["net"]]):
            raise ValueError(f"Unexpected or repeated route choice for {row['net']}")
        used[row["net"]].add(row["selected_pip"])
        by_case[row["case"]].append(row)
    attempts = table(run / "attempts.tsv")
    attempts_by_case = defaultdict(dict)
    for row in attempts:
        case, net, status = row["case"], row["net"], row["result"]
        if net in attempts_by_case[case] or status not in {"selected", "no-alternate"}:
            raise ValueError(f"Invalid route attempt for {net} in {case}")
        attempts_by_case[case][net] = status

    cases = {}
    for case, selection in sorted(by_case.items()):
        if attempts_by_case[case].keys() != baseline_muxes.keys():
            raise ValueError(f"Missing a target routing attempt in {case}")
        if {row["net"] for row in selection} != {net for net, status in attempts_by_case[case].items()
                                                if status == "selected"}:
            raise ValueError(f"Route selections disagree with the attempt report in {case}")
        pips_file = run / f"{case}-pips.txt"
        all_pips, normalized_case = snapshot(pips_file, normalizer.is_file())
        changes, route_throughs = changed_fields(grid, baseline, old_pips, all_pips)
        changed_muxes = set()
        for row in selection:
            old, new = row["baseline_pip"], row["selected_pip"]
            if old in all_pips or new not in all_pips - old_pips:
                raise ValueError(f"Wrong input mux state in {case} for {row['net']}")
            before, after = (pip_assignment(grid, choice)[1] for choice in (old, new))
            evidence = set(changes) & (before.keys() | after.keys())
            if not evidence:
                raise ValueError(f"No predicted physical input mux change for {row['net']}")
            changed_muxes.update(evidence)
        cases[case] = {
            "changed_positions": {position(coord): int(bit) for coord, bit in sorted(changes.items())},
            "selected_mux_positions": sorted(map(position, changed_muxes)),
            "selections": len(selection), "attempts": len(attempts_by_case[case]),
            "checkpoint_sha256": digest(run / f"{case}.dcp"),
            "pips_sha256": digest(pips_file),
            **normalized_case,
        }
        if route_throughs:
            cases[case]["lut_route_throughs"] = route_throughs
    if not cases:
        raise ValueError("No implemented route variants")
    result = {
        **TOOL, "scope": "Point-to-point fabric routes to fixed IMUX endpoints",
        "targets": len(targets), "targets_by_orientation_and_row": {f"{side}{row}": count
                                                                    for (side, row), count in sorted(scopes.items())},
        "source_sha256": {name: digest(source / name) for name in ("baseline.dcp", "baseline.bit", "targets.tsv",
                                                                  "imux_bank.v", "placements.tsv")},
        "route_evidence_sha256": {name: digest(run / name) for name in ("baseline-pips.txt", "selected.tsv",
                                                                      "attempts.tsv")},
        "cases": cases,
    }
    if normalized_baseline:
        result["routing_normalization"] = {"driver_sha256": digest(normalizer), **normalized_baseline}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("predict", "verify"))
    parser.add_argument("source", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--record-mux-choices", action="store_true",
                        help="include the selected interconnect switches in the verification report")
    parser.add_argument("--record-baseline-mux-choices", action="store_true",
                        help="also record baseline mux choices whose own fields changed")
    parser.add_argument("--record-implicit-mux-choices", action="store_true",
                        help="include changed implicit switches from the verified native route snapshots")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    database = Database(str(part.parent.parent), PART)
    grid = database.grid()
    baseline = read_stream(args.openxc7, part, args.source / "baseline.bit")
    plan = predictions(grid, baseline, args.source, args.run)
    plan["part_yaml_sha256"] = digest(part)
    driver = args.run / "driver.tcl"
    plan["driver_sha256"] = digest(driver if driver.is_file() else Path(__file__).with_name("imux_bank_routes.tcl"))
    source_driver = args.source / "baseline-driver.tcl"
    if source_driver.is_file():
        plan["baseline_driver_sha256"] = digest(source_driver)
    else:
        source_driver = Path(__file__).with_name("imux_bank_baseline.tcl")
    repair = args.run / "repair-driver.tcl"
    if repair.is_file():
        plan["repair_driver_sha256"] = digest(repair)
    priorities = args.run / "priorities.tsv"
    if priorities.is_file():
        plan["priorities"] = priority_evidence(priorities, table(args.run / "selected.tsv"))
    prior = args.run / "prior-selected.tsv"
    if prior.is_file():
        old = table(prior)
        last = max(row["case"] for row in old)
        earlier = {(row["net"], row["selected_pip"]) for row in old}
        later = {(row["net"], row["selected_pip"]) for row in table(args.run / "selected.tsv") if row["case"] > last}
        if earlier & later:
            raise ValueError("A resumed IMUX round repeated an earlier choice")
        plan["prior_selected_sha256"] = digest(prior)
        prior_frames = args.run / "prior-frame-predictions.json"
        if prior_frames.is_file():
            saved = json.loads(prior_frames.read_text())["cases"]
            if any(case != saved[name] for name, case in plan["cases"].items() if name <= last):
                raise ValueError("A previously generated bitstream has different frame predictions")
            plan["prior_frame_prediction_sha256"] = digest(prior_frames)
    cases = args.run / "cases.txt"
    manifest = args.run / "predictions.json"
    if args.phase == "predict":
        manifest.write_text(json_text(plan))
        cases.write_text("".join(f"{name}\n" for name in plan["cases"]))
        print(f"Predicted {sum(case['selections'] for case in plan['cases'].values())} selected switch changes")
        return
    if plan != json.loads(manifest.read_text()) or cases.read_text().splitlines() != list(plan["cases"]):
        raise ValueError("The saved route and frame predictions changed")
    mask = set()
    for name, case in plan["cases"].items():
        stream = args.run / f"{name}.bit"
        observed = read_stream(args.openxc7, part, stream)
        delta = {coordinate(coord): value for coord, value in case["changed_positions"].items()}
        unexplained = (baseline ^ observed) ^ delta.keys()
        if unexplained or any((coord in observed) != bool(value) for coord, value in delta.items()):
            first = position(min(unexplained)) if unexplained else "predicted polarity"
            raise ValueError(f"{name} differs at {len(unexplained)} frame positions, first {first}")
        mask.update(delta)
        case.update(bitstream_sha256=digest(stream), route_counts=route_counts(args.run / f"{name}-route.rpt"))
    muxes = {coord for case in plan["cases"].values() for coord in case["selected_mux_positions"]}
    report = {
        **plan, "status": "controlled-routing-verified", "positions": len(mask),
        "controlled_frame_masks": compact_masks(mask), "selected_mux_positions": sorted(muxes),
        "verification": "exact-decoded-frame-data-match", "prediction_sha256": digest(manifest),
        "source_driver_sha256": digest(source_driver),
        "bitstream_driver_sha256": digest(Path(__file__).with_name("imux_bank_bitstreams.tcl")),
        "prjxray_db": subprocess.check_output(["git", "-C", part.parent.parent, "rev-parse", "HEAD"],
                                               text=True).strip(),
    }
    if args.record_mux_choices or args.record_baseline_mux_choices:
        for row in table(args.run / "selected.tsv"):
            case = report["cases"][row["case"]]
            choices = [("selected_mux_choices", row["selected_pip"])]
            if args.record_baseline_mux_choices:
                baseline_pip = row["baseline_pip"]
                fields = pip_assignment(grid, baseline_pip)[1]
                if any(position(coord) in case["changed_positions"] for coord in fields):
                    choices.append(("baseline_mux_choices", baseline_pip))
            for group, choice in choices:
                tile, kind, source, destination = PIP.fullmatch(choice).groups()
                feature = f"{kind}.{destination}.{source}"
                case.setdefault(group, []).append({"tile": tile, "feature": feature})
    if args.record_implicit_mux_choices:
        directed = "routing_normalization" in report
        baseline_pips = args.run / "baseline-pips.txt"
        before, baseline_normalization = snapshot(baseline_pips, directed)
        native = {"baseline": {"pips_sha256": digest(baseline_pips), **baseline_normalization}}
        implicit = set()
        for name in plan["cases"]:
            case_pips = args.run / f"{name}-pips.txt"
            after, case_normalization = snapshot(case_pips, directed)
            implicit.update(implicit_choices(database, before, after))
            native[name] = {"pips_sha256": digest(case_pips), **case_normalization}
        report["implicit_mux_choices"] = [{"tile": tile, "feature": feature} for tile, feature in sorted(implicit)]
        report["native_pips_sha256"] = native
    (args.run / "imux-verification.json").write_text(json_text(report))
    print(f"Verified {len(plan['cases'])} grouped route variants at {len(mask)} positions, "
          f"including {len(muxes)} positions for the selected switches")


if __name__ == "__main__":
    main()
