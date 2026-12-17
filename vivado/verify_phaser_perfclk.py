#!/usr/bin/env python3
"""Verify native PHASER input routes through the four performance clock channels."""

import argparse
import json
from pathlib import Path

from prjxray.db import Database

from compare_fasm_replay import coordinate, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, checked_bits, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_mmcm_performance_clock import HCLK, IOI_REVISION, REVISION, ioi_mapping, physical_fields, source_feature, upstream
from verify_mmcm_performance_matrix import ioi_leg
from verify_ram_reference import compact_masks
import xc7target


def fixture(source, region):
    text = Path(__file__).with_name("phaser_perfclk_probe.v").read_text()
    if region == 1:
        text = (text.replace("MMCME2_ADV_X1Y0", "MMCME2_ADV_X1Y1").replace("PHASER_REF_X1Y0", "PHASER_REF_X1Y1")
                .replace("BUFR_X1Y0", "BUFR_X1Y4").replace("SLICE_X44Y4", "SLICE_X44Y54")
                .replace(".CLKIN1(osc)", ".CLKIN1(system_clock)"))
    return text.replace("PHASER_IN_PHY_X1Y0", f"PHASER_IN_PHY_X1Y{4 * region + source}")


def predict(run, reference, source, region, tables, grid):
    if (reference / "probe.v").read_text() != fixture(source, region):
        raise ValueError("The PHASER site or reference fixture differs")
    row = 26 + 52 * region
    hclk_tile, ioi_tile = f"HCLK_CMT_L_X106Y{row}", f"HCLK_IOI3_X113Y{row}"
    source_tiles = (f"CMT_TOP_L_LOWER_T_X106Y{row - 8}", f"CMT_TOP_L_UPPER_B_X106Y{row + 5}")
    source_tile = source_tiles[source // 2]
    kind = source_tile.rsplit("_X", 1)[0]
    group = ("CA", "DB")[source % 2]
    stub = f"{source_tile}/{kind}.CMT_PHASER_IN_{group}_RCLK->CMT_PHASER_IN_{'ABCD'[source]}_RCLK{source}"
    routes, fields, features = {}, {}, {}
    baseline = set((run / "baseline-pips.txt").read_text().splitlines())
    for channel in range(4):
        case = f"round-{channel + 1:02d}"
        mux = f"{hclk_tile}/{HCLK}.HCLK_CMT_PHASERIN_RCLK{source}->>HCLK_CMT_MUX_PHSR_PERFCLK{channel}"
        # The first BUFR in the selected region uses leaf 2 for all four routes.
        selected = {mux, *ioi_leg(ioi_tile, channel, 2)}
        routes[case] = sorted(selected | {stub})
        fields[case] = physical_fields({(0, pip) for pip in selected}, tables, grid)
        _, _, feature = source_feature(mux)
        features[feature] = tables[HCLK][feature]
    if (run / "cases.txt").read_text().splitlines() != list(routes):
        raise ValueError("Expected the four planned PHASER routes")
    (unchanged,) = (case for case, pips in routes.items() if set(pips) == baseline)
    universe = set().union(*(values.keys() for values in fields.values()))
    absolute = {case: {key: values.get(key, 0) for key in sorted(universe)} for case, values in fields.items()}
    delta = {case: {key: value for key, value in values.items() if value != absolute[unchanged][key]}
             for case, values in absolute.items()}
    return {"upstream_revision": REVISION, "ioi_revision": IOI_REVISION, "source_features": features,
            "source_index": source, "baseline_case": unchanged, "routes": routes,
            "absolute_fields": absolute, "signed_delta": delta,
            "baseline_checkpoint_sha256": digest(reference / "reference.dcp"),
            "baseline_bitstream_sha256": digest(reference / "reference.bit")}


def verify(run, reference, toolchain, part, plan, region):
    baseline = read_stream(toolchain, part, reference / "reference.bit")
    evidence, covered = {}, set()
    for case, prediction in plan["signed_delta"].items():
        pips = run / f"{case}-pips.txt"
        if pips.read_text().splitlines() != plan["routes"][case]:
            raise ValueError(f"Unexpected PHASER route in {case}")
        routes = route_counts(run / f"{case}-route.rpt")
        if routes.get("nets with fixed routing", 0) != int(case != plan["baseline_case"]):
            raise ValueError(f"Unexpected fixed routes in {case}")
        bitstream = run / f"{case}.bit"
        frame_data = read_stream(toolchain, part, bitstream)
        checked_bits(frame_data, {coordinate(key): value for key, value in plan["absolute_fields"][case].items()}, case)
        measured = changes(baseline, frame_data)
        if to_absolute(measured) != prediction:
            raise ValueError(f"Unexpected complete signed PHASER frame changes in {case}: {to_absolute(measured)}")
        covered.update(measured)
        evidence[case] = {"bitstream_sha256": digest(bitstream), "pips_sha256": digest(pips), "route_counts": routes,
                          "checkpoint_sha256": digest(run / f"{case}.dcp"), "complete_signed_delta": prediction}
    return {**TOOL, **plan, "status": "controlled-phaser-performance-clock-verified", "cases": evidence,
            "scope": "One PHASER source and one fixed regional load across all four performance clock channels",
            "tile": f"HCLK_CMT_L_X106Y{26 + 52 * region}", "controlled_frame_masks": compact_masks(covered),
            "predictions_sha256": digest(run / "predictions.json"), "verifier_sha256": digest(Path(__file__))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "predict", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("reference", type=Path, nargs="?")
    parser.add_argument("--source-index", type=int, choices=range(4), default=0)
    parser.add_argument("--region", type=int, choices=(0, 1), default=0)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if args.phase == "prepare":
        args.run.mkdir(parents=True, exist_ok=True)
        with (args.run / "probe.v").open("x") as output:
            output.write(fixture(args.source_index, args.region))
        return
    if args.reference is None:
        parser.error("supply the routed reference directory")
    repository = args.openxc7 / "share/prjxray-db"
    family = repository / xc7target.family()
    grid = Database(family, PART).grid()
    tables = {**upstream(repository), "HCLK_IOI3": ioi_mapping(repository)}
    plan = predict(args.run, args.reference, args.source_index, args.region, tables, grid)
    sealed = args.run / "predictions.json"
    if args.phase == "predict":
        with sealed.open("x") as output:
            output.write(json_text(plan))
        return
    if json.loads(sealed.read_text()) != plan:
        raise ValueError("The PHASER prediction differs from the sealed plan")
    print(json_text(verify(args.run, args.reference, args.openxc7, family / PART / "part.yaml", plan, args.region)), end="")


if __name__ == "__main__":
    main()
