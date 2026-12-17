#!/usr/bin/env python3
"""Verify all four MMCM output selections on each performance channel."""

import argparse
import json
from pathlib import Path
import re

from prjxray.db import Database

from compare_fasm_replay import route_counts
from verify_io_differential_slots import changes, to_absolute
from verify_mmcm_performance_clock import (
    CMT, CROSS_CHANNELS, HCLK, IOI_REVISION, PART, REVISION, TILES, TOOL, checked_bits,
    coordinate, digest, ioi_mapping, physical_fields, read_pips, read_stream, regional_pips,
    source_feature, upstream,
)
from verify_ram_reference import compact_masks
import xc7target


CHANNELS = {**CROSS_CHANNELS,
            "remaining_a": {index: (channel, channel) for index, channel in enumerate((1, 0, 2, 3))},
            "remaining_b": {index: (channel, channel) for index, channel in enumerate((0, 1, 2, 3))}}
FIXED = {"base": 0, "open": 3, "rotated": 4, "remaining_a": 4, "remaining_b": 4}


def ioi_leg(tile, channel, local_input):
    return (f"{tile}/HCLK_IOI3.HCLK_IOI_IOCLK_PLL{channel}->>HCLK_IOI_IO_PLL_CLK{channel}_DMUX",
            f"{tile}/HCLK_IOI3.HCLK_IOI_IO_PLL_CLK{channel}_DMUX->>HCLK_IOI_RCLK{channel}",
            f"{tile}/HCLK_IOI3.HCLK_IOI_RCLK{channel}->>HCLK_IOI_RCLK_BEFORE_DIV{local_input}")


def predict_region(folder, region, tables, grid):
    ioi = f"HCLK_IOI3_X113Y{(26, 78)[region]}"
    base = read_pips(folder, "base")
    sink = re.compile(rf"{ioi}/HCLK_IOI3\.HCLK_IOI_RCLK[0-3]->>HCLK_IOI_RCLK_BEFORE_DIV([0-3])")
    leaves = {index: int(match[1]) for index, pip in base if (match := sink.fullmatch(pip))}
    if leaves.keys() != set(range(4)):
        raise ValueError(f"The baseline does not use all four clock input sites in {folder}")
    routes = {label: {(index, pip) for index, (channel, hclk) in by_output.items()
                      for pip in (*regional_pips(TILES[region], index, channel, hclk), *ioi_leg(ioi, hclk, leaves[index]))}
              for label, by_output in CHANNELS.items()}
    if routes["base"] != base:
        raise ValueError(f"The physical baseline routes differ in {folder}")
    fields = {case: physical_fields(pips, tables, grid) for case, pips in routes.items()}
    scope = set().union(*(values.keys() for values in fields.values()))
    absolute = {case: {key: values.get(key, 0) for key in scope} for case, values in fields.items()}
    deltas = {case: {key: value for key, value in values.items() if value != absolute["base"][key]}
              for case, values in absolute.items()}
    return {"site": f"MMCME2_ADV_X1Y{region}", "base_checkpoint_sha256": digest(folder / "base.dcp"),
            "expected_routes": {case: sorted(map(list, pips)) for case, pips in routes.items()},
            "expected_absolute": absolute, "complete_deltas": deltas}


def verify_region(folder, plan, region, openxc7, part_file, tables, predictions, earlier):
    baseline = read_stream(openxc7, part_file, folder / "base.bit")
    measured, tested, evidence = set(), {}, {}
    for case, route in plan["expected_routes"].items():
        selected = {tuple(pair) for pair in route}
        if selected != read_pips(folder, case):
            raise ValueError(f"The physical switch selection differs in {folder}/{case}")
        counts = route_counts(folder / f"{case}-route.rpt")
        if counts["routable nets"] != 34 + region or counts.get("nets with fixed routing", 0) != FIXED[case]:
            raise ValueError(f"Unexpected routing control counts in {folder}/{case}")
        stream = folder / f"{case}.bit"
        bits = read_stream(openxc7, part_file, stream)
        fields = {coordinate(key): value for key, value in plan["expected_absolute"][case].items()}
        checked_bits(bits, fields, f"absolute performance-clock matrix fields in {folder}/{case}")
        delta = changes(baseline, bits)
        if to_absolute(delta) != plan["complete_deltas"][case]:
            raise ValueError(f"Unexpected complete signed frame delta in {folder}/{case}")
        measured.update(delta)
        for _, pip in selected:
            _, kind, key = source_feature(pip)
            tested[key] = tables[kind][key]
        evidence[case] = {"complete_signed_frame_delta": to_absolute(delta), "bitstream_sha256": digest(stream),
                          "checkpoint_sha256": digest(folder / f"{case}.dcp"), "route_counts": counts,
                          "full_target_pips_sha256": digest(folder / f"{case}-pips.tsv")}
    existing = json.loads((earlier / "verification.json").read_text())
    if existing["tiles"] != TILES[region] or existing["upstream_revision"] != REVISION:
        raise ValueError("The earlier within-pair verification is for a different clock region or database")
    combined = set(existing["source_features"]) | tested.keys()
    all_cmt = {f"{CMT}.CMT_L_LOWER_B_CLK_PERF{channel}.CMT_LR_LOWER_B_MMCM_CLKOUT{output}"
               for channel in range(4) for output in range(4)}
    all_hclk = {f"{HCLK}.HCLK_CMT_MUX_PHSR_PERFCLK{sink}.HCLK_CMT_MUX_MMCM_MUXED{source}"
                for sink in range(4) for source in range(4) if sink // 2 == source // 2}
    if not (all_cmt | all_hclk) <= combined:
        raise ValueError("Some declared performance-clock switch choices remain unverified")
    return {**TOOL, "status": "controlled-mmcm-performance-clock-verified", "site": plan["site"], "tiles": TILES[region],
            "scope": "Transfer of the four-by-four MMCM output switch matrix and regional I/O clock routes",
            "upstream_revision": REVISION, "source_features": tested, "verification": evidence,
            "predictions_sha256": digest(predictions), "within_pair_proof_sha256": digest(earlier / "verification.json"),
            "verified_selector_counts_within_scope": {CMT: len(all_cmt), HCLK: len(all_hclk)},
            "absolute_positions_checked_per_case": len(plan["expected_absolute"]["base"]),
            "changed_positions": len(measured), "controlled_frame_masks": compact_masks(measured)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("predict", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--within-pair-runs", type=Path, nargs=2, metavar=("LOWER", "UPPER"))
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    repository = args.openxc7 / "share/prjxray-db"
    artix = repository / xc7target.family()
    part_file = artix / PART / "part.yaml"
    tables = upstream(repository) | {"HCLK_IOI3": ioi_mapping(repository)}
    grid = Database(str(artix), PART).grid()
    regions = {f"region{region}": predict_region(args.run / f"region{region}", region, tables, grid) for region in TILES}
    plan = {"part": PART, "upstream_clock_mux_revision": REVISION, "unchanged_ioi_revision": IOI_REVISION, "regions": regions}
    path = args.run / "predictions.json"
    if args.phase == "predict":
        with path.open("x") as output:
            output.write(json.dumps(plan, indent=2, sort_keys=True) + "\n")
        return
    if args.within_pair_runs is None:
        parser.error("verify requires the two accepted --within-pair-runs")
    if json.loads(path.read_text()) != plan:
        raise ValueError("The saved full timing-switch matrix differs from the candidate mappings")
    for region, (name, case) in enumerate(regions.items()):
        folder = args.run / name
        result = verify_region(folder, case, region, args.openxc7, part_file, tables, path, args.within_pair_runs[region])
        (folder / "verification.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
