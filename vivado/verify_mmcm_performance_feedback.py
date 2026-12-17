#!/usr/bin/env python3
"""Verify four regional clock taps while preserving the dedicated MMCM feedback."""

import argparse
import csv
import json
from pathlib import Path
import re

from prjxray.db import Database

from compare_fasm_replay import route_counts
from verify_io_differential_slots import changes, to_absolute
from verify_mmcm_performance_clock import (
    CMT, HCLK, IOI_REVISION, PART, REVISION, TILES, TOOL, checked_bits, coordinate, digest, fixture,
    ioi_mapping, open_constraints, physical_fields, read_stream, source_feature, upstream,
)
from verify_mmcm_performance_matrix import ioi_leg
from verify_ram_reference import compact_masks
import xc7target


def feedback_fixture(region, open_build=False):
    source = fixture(region).replace("if (index < 4)", "if (index == 0)")
    source = source.replace("buffer (.I(raw[index]), .O(domain[index]), .CE",
                            "buffer (.I(feedback), .O(domain[index]), .CE")
    if open_build:
        source = source.replace("    for (genvar index =", "    genvar index;\n    generate for (index =")
        source = source.replace("    end\n    assign led", "    end endgenerate\n    assign led")
    return source


def regional_switches(tiles, ioi, channel, leaf):
    return {
        f"{tiles[CMT]}/{CMT}.CMT_LR_LOWER_B_MMCM_CLKFBOUT->>CMT_L_LOWER_B_CLK_PERF{channel}",
        f"{tiles[HCLK]}/{HCLK}.HCLK_CMT_MUX_MMCM_MUXED{channel}->>HCLK_CMT_MUX_PHSR_PERFCLK{channel}",
        *ioi_leg(ioi, channel, leaf),
    }


def predict_region(folder, region, tables, grid):
    if (folder / "probe.v").read_text() != feedback_fixture(region):
        raise ValueError(f"The native feedback fixture differs in {folder}")
    tiles = TILES[region]
    ioi = f"HCLK_IOI3_X113Y{(26, 78)[region]}"
    with (folder / "performance-paths.tsv").open() as source:
        rows = list(csv.DictReader(source, delimiter="\t"))
    if len(rows) != 7 or {row["input_driver"] for row in rows} != {"clocks/CLKFBOUT"}:
        raise ValueError(f"Expected a dedicated feedback route with a regional tap in {folder}")
    routes = {row["pip"] for row in rows}
    feedback = {
        f"{tiles[CMT]}/{CMT}.CMT_LR_LOWER_B_MMCM_CLKFBOUT->>CMT_LR_LOWER_B_CLKFBOUT2IN",
        f"{tiles[CMT]}/{CMT}.CMT_LR_LOWER_B_CLKFBOUT2IN->>CMT_LR_LOWER_B_MMCM_CLKFBIN",
    }
    if not feedback <= routes:
        raise ValueError(f"The dedicated feedback path is missing in {folder}")
    branch = routes - feedback
    mux, = (m for pip in branch if (m := re.search(r"MMCM_CLKFBOUT->>CMT_L_LOWER_B_CLK_PERF([0-3])$", pip)))
    leaf, = (m for pip in branch if (m := re.search(r"HCLK_IOI_RCLK_BEFORE_DIV([0-3])$", pip)))
    chosen = {"base": branch} | {str(channel): regional_switches(tiles, ioi, channel, int(leaf[1]))
                                for channel in range(4)}
    if chosen[mux[1]] != branch:
        raise ValueError(f"The baseline feedback route uses an unexpected regional path in {folder}")
    fields = {case: physical_fields({(0, pip) for pip in selected}, tables, grid) for case, selected in chosen.items()}
    universe = set().union(*(assignments.keys() for assignments in fields.values()))
    absolute = {case: {key: assignments.get(key, 0) for key in universe} for case, assignments in fields.items()}
    deltas = {case: {key: value for key, value in assignments.items() if value != absolute["base"][key]}
              for case, assignments in absolute.items()}
    return {"routes": {name: sorted(pips | feedback) for name, pips in chosen.items()},
            "expected_absolute_fields": absolute, "complete_signed_delta": deltas,
            "reference_checkpoint_sha256": digest(folder / "perf-clock.dcp")}


def verify_region(folder, region, openxc7, layout, region_plan, tables, saved):
    baseline = read_stream(openxc7, layout, folder / "base.bit")
    roles, observed = set(), {}
    for case, expected in region_plan["complete_signed_delta"].items():
        raw = folder / f"{case}.bit"
        pips = folder / f"{case}-pips.tsv"
        if pips.read_text().splitlines() != region_plan["routes"][case]:
            raise ValueError(f"The feedback route changed in {folder}/{case}")
        counts = route_counts(folder / f"{case}-route.rpt")
        if counts.get("nets with fixed routing", 0) != int(case != "base"):
            raise ValueError(f"Unexpected number of fixed feedback nets in {folder}/{case}")
        frame_bits = read_stream(openxc7, layout, raw)
        fields = {coordinate(key): value for key, value in region_plan["expected_absolute_fields"][case].items()}
        checked_bits(frame_bits, fields, f"{folder}/{case}")
        measured = changes(baseline, frame_bits)
        if to_absolute(measured) != expected:
            raise ValueError(f"Unexpected complete signed frame delta in {folder}/{case}")
        roles.update(measured)
        observed[case] = {"complete_signed_delta": expected, "bit_sha256": digest(raw), "pips_sha256": digest(pips),
                          "checkpoint_sha256": digest(folder / f"{case}.dcp")}
    features = {}
    for path in region_plan["routes"].values():
        for pip in path:
            _, kind, feature = source_feature(pip)
            if re.search(r"\.CMT_L_LOWER_B_CLK_PERF[0-3]\.CMT_LR_LOWER_B_MMCM_CLKFBOUT$", feature):
                features[feature] = tables[kind][feature]
    if len(features) != 4:
        raise ValueError(f"Missing feedback switch choices in {folder}")
    return {**TOOL, "status": "controlled-mmcm-performance-clock-verified", "site": f"MMCME2_ADV_X1Y{region}",
            "scope": "Dedicated MMCM feedback with a fixed regional clock load in each of the four performance channels",
            "tiles": TILES[region], "source_features": features, "upstream_revision": REVISION,
            "predictions_sha256": digest(saved), "controlled_frame_masks": compact_masks(roles), "cases": observed,
            "absolute_positions": len(region_plan["expected_absolute_fields"]["base"])}


def verify_open(folder, build, region, openxc7, layout, region_plan, grid, tables):
    pins = open_constraints().replace("MMCME2_ADV_X1Y0", f"MMCME2_ADV_X1Y{region}")
    if ((build / "source.v").read_text() != feedback_fixture(region, open_build=True)
            or (build / "constraints.xdc").read_text() != pins):
        raise ValueError("The open feedback fixture changed")
    used = {row for row in (build / "design.fasm").read_text().splitlines()
            if ".CMT_L_LOWER_B_CLK_PERF" in row or ".HCLK_CMT_MUX_PHSR_PERFCLK" in row}
    case_options = []
    for case in map(str, range(4)):
        pips = set()
        requested = set()
        for pip in region_plan["routes"][case]:
            tile, _, name = source_feature(pip)
            selector = name.split(".", 1)[1]
            if selector.startswith(("CMT_L_LOWER_B_CLK_PERF", "HCLK_CMT_MUX_PHSR_PERFCLK")):
                pips.add((0, pip))
                requested.add(f"{tile}.{selector}")
        if requested == used:
            case_options.append((case, pips))
    if len(case_options) != 1:
        raise ValueError("The open feedback route differs from the controlled switch choices")
    (case, pips), = case_options
    expected = physical_fields(pips, tables, grid)
    fields = {coordinate(key): value for key, value in expected.items()}
    native, stream = folder / f"{case}.bit", build / "design.bit"
    checked_bits(read_stream(openxc7, layout, native), fields, "native feedback route")
    checked_bits(read_stream(openxc7, layout, stream), fields, "open feedback route")
    for payload in build.glob("encoder.*/project.bin"):
        if (payload.parent / "artifacts.sha256").is_file() and digest(payload) == digest(payload.with_name("reference.bin")):
            break
    else:
        raise ValueError("Missing a byte-exact Rust payload for the feedback route")
    return {**TOOL, "status": "absolute-mmcm-performance-feedback-route-match", "site": f"MMCME2_ADV_X1Y{region}",
            "hardware": "pending", "verified_channel": int(case), "absolute_fields": expected,
            "open_fasm_features": sorted(used), "open_bitstream_sha256": digest(stream),
            "vivado_bitstream_sha256": digest(native), "rust_payload_sha256": digest(payload),
            "open_feature_ledger_sha256": digest(build / "feature-ledger.tsv")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "prepare-open", "predict", "verify", "verify-open"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--region", type=int, choices=TILES, default=0)
    parser.add_argument("--build", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    run = args.run
    if args.phase in ("prepare", "prepare-open"):
        run.mkdir()
        if args.phase == "prepare-open":
            (run / "probe.v").write_text(feedback_fixture(args.region, open_build=True))
            (run / "pins.xdc").write_text(open_constraints().replace("MMCME2_ADV_X1Y0", f"MMCME2_ADV_X1Y{args.region}"))
        else:
            for region in TILES:
                folder = run / f"region{region}"
                folder.mkdir()
                (folder / "probe.v").write_text(feedback_fixture(region))
        return
    repository = args.openxc7 / "share/prjxray-db"
    artix = repository / xc7target.family()
    layout = artix / PART / "part.yaml"
    tables = upstream(repository) | {"HCLK_IOI3": ioi_mapping(repository)}
    grid = Database(str(artix), PART).grid()
    regions = {f"region{region}": predict_region(run / f"region{region}", region, tables, grid) for region in TILES}
    record = {"part": PART, "xray_fork_revision": REVISION, "ioi_revision": IOI_REVISION, "regions": regions}
    saved = run / "predictions.json"
    if args.phase == "predict":
        with saved.open("x") as output:
            output.write(json.dumps(record, indent=2, sort_keys=True) + "\n")
        return
    if json.loads(saved.read_text()) != record:
        raise ValueError("The saved feedback route predictions differ from the fixtures")
    for region, name in enumerate(regions):
        folder = run / name
        proof = verify_region(folder, region, args.openxc7, layout, regions[name], tables, saved)
        (folder / "verification.json").write_text(json.dumps(proof, indent=2, sort_keys=True) + "\n")
    if args.phase == "verify-open":
        if args.build is None:
            parser.error("Provide the open regional feedback build")
        name = f"region{args.region}"
        proof = verify_open(run / name, args.build, args.region, args.openxc7, layout, regions[name], grid, tables)
        print(json.dumps(proof, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
