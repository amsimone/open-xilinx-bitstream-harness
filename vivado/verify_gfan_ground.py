#!/usr/bin/env python3
"""Verify the named constant-ground sources at Basys 3 GFAN selectors."""

import argparse
import csv
import json
from pathlib import Path

from prjxray.db import Database

from compare_fasm_replay import route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream, write_files
from verify_imux_bank import routing_assignment
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


SITES = {
    "pilot": (("INT_L_X12Y102", "SLICE_X17Y102"), ("INT_L_X12Y114", "SLICE_X17Y114"),
              ("INT_R_X13Y126", "SLICE_X19Y126")),
    "transfer": (("INT_L_X4Y65", "SLICE_X5Y65"), ("INT_L_X26Y77", "SLICE_X41Y77"),
                 ("INT_R_X31Y87", "SLICE_X49Y87")),
}
SELECTORS = (("left_fan0", "GFAN0", "A3", 0), ("left_fan1", "GFAN1", "A6", 5),
             ("right_fan0", "GFAN0", "A3", 0))


def fixture(profile):
    rows = ["label\ttile\tsite\tgf\tpin"]
    for (tile, site), (label, mux, pin, _) in zip(SITES[profile], SELECTORS, strict=True):
        rows.append("\t".join((label, tile, site, mux, pin)))
    return "\n".join(rows) + "\n"


def prediction(grid, baseline, profile):
    values, selected, required_pips = {}, [], set()
    for (tile, site), (_, mux, pin, number) in zip(SITES[profile], SELECTORS, strict=True):
        tile_type, _, location = tile.partition("_X")
        side = tile_type[-1]
        clb_type = f"CLBLL_{side}"
        clb = f"{clb_type}_X{location}"
        slice_number = int(site.split("X", 1)[1].split("Y", 1)[0]) % 2
        imux = f"IMUX{'_L' if side == 'L' else ''}{number}"
        ground = f"{tile}/{tile_type}.GND_WIRE->>{mux}"
        selected.append({"tile": tile, "feature": f"{tile_type}.{mux}.GND_WIRE"})
        for pip in (ground, f"{tile}/{tile_type}.{mux}->>{imux}",
                    f"{clb}/{clb_type}.CLBLL_IMUX{number}->CLBLL_L_{pin}"):
            required_pips.add(pip)
            _, bits = routing_assignment(grid, pip)
            if any(coord in values and values[coord] != value for coord, value in bits.items()):
                raise ValueError(f"Conflicting assignments for {pip}")
            values.update(bits)
        info = grid.gridinfo_at_tilename(clb)
        mapper = grid.get_tile_segbits_at_tilename(clb)
        pin_bit = 1 << (int(pin[1:]) - 1)
        for index in range(64):
            feature = f"{clb_type}.SLICEL_X{slice_number}.ALUT.INIT[{index:02d}]"
            (_, bit), = mapper.feature_to_bits(info.bits, feature)
            coordinate = f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32
            if coordinate in values:
                raise ValueError(f"Conflicting LUT field {feature}")
            values[coordinate] = bool(index & pin_bit) == bit.isset
    delta = {coord: int(value) for coord, value in values.items() if (coord in baseline) != value}
    return delta, selected, sorted(required_pips)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "predict", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("profile", choices=SITES)
    parser.add_argument("--reference", type=Path, help="bitstream of the routed design before adding the ground-fed LUTs")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    source = fixture(args.profile)
    if args.phase == "prepare":
        write_files(args.run, {"choices.tsv": source})
        return
    if args.reference is None:
        parser.error("predict and verify require the original routed reference bitstream")
    if (args.run / "choices.tsv").read_text() != source:
        raise ValueError("The selected ground fixture positions differ from the specified profile")
    database = xc7target.database(args.openxc7)
    part = database / PART / "part.yaml"
    baseline = read_stream(args.openxc7, part, args.reference)
    delta, selected, pips = prediction(Database(str(database), PART).grid(), baseline, args.profile)
    plan = {**TOOL, "profile": args.profile, "scope": "Ground PIPs to GFAN0 or GFAN1 delivered to three fixed LUT1 taps",
            "fixture_sha256": digest(args.run / "choices.tsv"), "original_bitstream_sha256": digest(args.reference),
            "required_pips": pips, "changed_positions": to_absolute(delta), "selected_mux_choices": selected}
    manifest = args.run / "ground-plan.json"
    if args.phase == "predict":
        with manifest.open("x") as file:
            file.write(json_text(plan))
        return
    if json.loads(manifest.read_text()) != plan:
        raise ValueError("The saved ground predictions differ from the selected fixture")
    if (args.run / "active-ground-pips.txt").read_text().splitlines() != pips:
        raise ValueError("Vivado selected a different ground route")
    routes = route_counts(args.run / "baseline-route.rpt")
    if routes["nets with routing errors"]:
        raise ValueError("The ground-controlled reference has routing errors")
    target = args.run / "baseline.bit"
    if changes(baseline, read_stream(args.openxc7, part, target)) != delta:
        raise ValueError("The complete signed frame delta disagrees with the ground prediction")
    case = {"changed_positions": plan["changed_positions"], "selected_mux_choices": selected,
            "selections": len(selected), "bitstream_sha256": digest(target)}
    report = {**plan, "status": "controlled-routing-verified", "verification": "exact-decoded-frame-data-match",
              "positions": len(delta), "controlled_frame_masks": compact_masks(delta),
              "prediction_sha256": digest(manifest), "routes": routes, "cases": {"ground": case}}
    (args.run / "ground-verification.json").write_text(json_text(report))
    print(f"Verified {len(selected)} ground-to-GFAN choices across {len(delta)} signed frame positions")


if __name__ == "__main__":
    main()
