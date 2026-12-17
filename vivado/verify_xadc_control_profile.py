#!/usr/bin/env python3
"""Verify the fixed MONITOR input connections and shared XADC control bit."""

import argparse
from functools import partial
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import coordinate, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, checked_bits, json_text, read_stream
from verify_directed_routes import PIP
from verify_imux_bank import changed_fields
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
from verify_xadc_presence import DCLK_POLARITY, PRESENCE
import xc7target


TILE = "MONITOR_BOT_X46Y79"
SITE = "XADC_X0Y0"
FLAG = "00000919_050_13"
CONTROLS = ("CONVST", "DEN", "DWE", "RESET")
DCLK_PIP = f"{TILE}/MONITOR_BOT.MONITOR_CLK1_0->MONITOR_DCLK"
VARIANTS = {"den_low": ".DEN(1'b0)", "den_high": ".DEN(1'b1)",
            "mixed": ".DEN(switch0), .DWE(switch1), .RESET(switch1), .CONVST(switch0)"}


def prepare(run):
    discovery = {"base": "", **{pin: f".{pin}(switch0)" for pin in CONTROLS},
                 "DCLK": ".DCLK(local_clock)", "CONVSTCLK": ".CONVSTCLK(local_clock)"}
    transfer = {"base": "", "active": ".DEN(switch1)"}
    for label, row, cases in (("discovery", 40, discovery), ("transfer", 44, transfer), ("variants", 40, VARIANTS)):
        for variant, connection in cases.items():
            directory = run / label / variant
            directory.mkdir(parents=True)
            (directory / "probe.v").write_text(
                "module xadc_presence_probe(input wire clk, input wire switch0, input wire switch1, output wire led);\n"
                f'    (* DONT_TOUCH = "TRUE", LOC = "SLICE_X8Y{row}", BEL = "A6LUT", LOCK_PINS = "I0:A1,I1:A2" *)\n'
                "    LUT2 #(.INIT(4'h9)) output_lut (.I0(switch0), .I1(switch1), .O(led));\n"
                "    wire local_clock;\n"
                f'    (* DONT_TOUCH = "TRUE", LOC = "SLICE_X8Y{row + 1}", BEL = "AFF" *)\n'
                "    FDRE #(.INIT(1'b0)) clock_driver (.C(clk), .D(switch1), .CE(1'b1), .R(1'b0), .Q(local_clock));\n"
                f'    (* DONT_TOUCH = "TRUE", LOC = "{SITE}" *) XADC #(.INIT_42(16\'h0000)) monitor ({connection});\n'
                "endmodule\n"
            )


def connection_names(pips):
    names = {}
    for pip in pips:
        tile, kind, source, sink = PIP.fullmatch(pip).groups()
        if tile != TILE or kind != "MONITOR_BOT" or not sink.startswith("MONITOR_"):
            raise ValueError(f"Unexpected XADC control PIP {pip}")
        names[sink.removeprefix("MONITOR_")] = f"{kind}.{sink}.{source}"
    if set(names) != set(CONTROLS) or len(pips) != len(CONTROLS):
        raise ValueError("Expected exactly the four fixed control connections")
    return sorted(names.values())


def base_case(run, read, monitor_pips):
    base = run / "base"
    baseline = read(base / "reference.bit")
    checked_bits(baseline, {coordinate(PRESENCE): True, coordinate(DCLK_POLARITY): True,
                            coordinate(FLAG): False}, str(base))
    cells = (base / "cells.tsv").read_text()
    if f"monitor\t{SITE}\tXADC.XADC\tXADC" not in cells.splitlines():
        raise ValueError(f"Missing the placed XADC in {base}")
    before = set((base / "pips.tsv").read_text().splitlines())
    if not monitor_pips <= before:
        raise ValueError(f"Missing one of the four grounded XADC controls in {base}")
    return baseline, before, cells


def predict_case(base, variant, baseline, before, cells, grid, *, fields=None, added_site_pip=None):
    if (variant / "cells.tsv").read_text() != cells:
        raise ValueError(f"Unrelated placement changed in {variant}")
    after = set((variant / "pips.tsv").read_text().splitlines())
    local = {pip for pip in before ^ after if pip.startswith(TILE + "/")}
    if local != ({added_site_pip} if added_site_pip else set()) or local & before:
        raise ValueError(f"Unexpected change in fixed XADC site PIPs in {variant}")
    routing, lut_routes = changed_fields(grid, baseline, before, after - local)
    surrounding = {position: int(value) for position, value in to_absolute(routing).items()}
    fields = {FLAG: 1} if fields is None else fields
    if lut_routes or FLAG in surrounding or surrounding.keys() & fields.keys():
        raise ValueError(f"Unexpected surrounding switch changes in {variant}")
    return {"base_sha256": digest(base / "reference.bit"), "base_pips_sha256": digest(base / "pips.tsv"),
            "active_pips_sha256": digest(variant / "pips.tsv"), "active_site": SITE,
            "route_counts": route_counts(variant / "route-status.rpt"), "surrounding_delta": surrounding,
            "complete_signed_delta": surrounding | fields}


def verify_case(variant, baseline, read, prediction):
    image = variant / "reference.bit"
    observed = to_absolute(changes(baseline, read(image)))
    if observed != prediction["complete_signed_delta"]:
        raise ValueError(f"Unexplained frame changes in {variant}")
    return {**prediction, "bitstream_sha256": digest(image), "checkpoint_sha256": digest(variant / "reference.dcp"),
            "source_sha256": digest(variant / "probe.v"), "placed_cells_sha256": digest(variant / "cells.tsv")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("discovery", nargs="?", type=Path)
    parser.add_argument("transfer", nargs="?", type=Path)
    parser.add_argument("presence_evidence", nargs="?", type=Path)
    parser.add_argument("presence_plan", nargs="?", type=Path)
    parser.add_argument("predictions", nargs="?", type=Path)
    parser.add_argument("--prepare", type=Path)
    parser.add_argument("--predict", action="store_true")
    parser.add_argument("--convstclk-inversion", type=Path)
    parser.add_argument("--control-variants", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if args.prepare:
        if any((args.discovery, args.transfer, args.presence_evidence, args.presence_plan, args.predictions,
                args.predict, args.convstclk_inversion, args.control_variants)):
            parser.error("--prepare requires only the new fixture directory")
        prepare(args.prepare)
        return
    if not all((args.discovery, args.transfer, args.presence_evidence, args.presence_plan, args.predictions)):
        parser.error("supply the two fixture directories, presence evidence and plan, and activity predictions")
    presence = json.loads(args.presence_evidence.read_text())
    if (presence["part"] != PART or presence["status"] != "controlled-xadc-presence-verified"
            or digest(args.presence_plan) != presence["predictions_sha256"]):
        raise ValueError("Unexpected XADC presence evidence")
    monitor = set(json.loads(args.presence_plan.read_text())["monitor_site_pips"])
    names = connection_names(monitor)
    db = xc7target.database(args.openxc7)
    grid = Database(db, PART).grid()
    read = partial(read_stream, args.openxc7, db / PART / "part.yaml")
    found = base_case(args.discovery, read, monitor)
    heldout = base_case(args.transfer, read, monitor)
    if found[2] == heldout[2] or found[1] == heldout[1]:
        raise ValueError("Expected an independently placed and routed XADC transfer")
    pilot = predict_case(args.discovery / "base", args.discovery / "DEN", *found, grid)
    verification = predict_case(args.transfer / "base", args.transfer / "active", *heldout, grid)
    if pilot["surrounding_delta"] == verification["surrounding_delta"]:
        raise ValueError("Expected different surrounding switches for the transferred DEN connection")
    plan = {**TOOL, "scope": "DEN driven through a different physical route with all XADC site PIPs preserved",
            "hypothesis": f"Selectively activating the XADC DEN net sets position {FLAG}", "flag": FLAG,
            "pilot": pilot, "heldout": verification, "native_pilot_sha256": digest(args.discovery / "DEN/reference.bit")}
    if args.predict:
        verify_case(args.discovery / "DEN", found[0], read, pilot)
        with args.predictions.open("x") as stream:
            stream.write(json_text(plan))
        return
    if plan != json.loads(args.predictions.read_text()):
        raise ValueError("The independently routed XADC comparison differs from the sealed prediction")
    if not args.convstclk_inversion or not args.control_variants:
        parser.error("verification requires --convstclk-inversion and --control-variants")
    inversion = json.loads(args.convstclk_inversion.read_text())
    if (inversion["part"] != PART or inversion["status"] != "controlled-xadc-clock-inversion-verified"
            or inversion["feature"] != "MONITOR_BOT.XADC.ZINV_CONVSTCLK"):
        raise ValueError("Unexpected XADC conversion-clock inversion evidence")
    (polarity,) = inversion["signed_delta"]["inverted"]
    if inversion["signed_delta"]["inverted"][polarity] != 0:
        raise ValueError("Expected the conversion-clock inversion to clear its polarity bit")
    cases = {}
    clock_fields = {"DCLK": {}, "CONVSTCLK": {polarity: 1}}
    for name in (*CONTROLS, *clock_fields):
        variant = args.discovery / name
        prediction = predict_case(args.discovery / "base", variant, *found, grid, fields=clock_fields.get(name),
                                  added_site_pip=DCLK_PIP if name == "DCLK" else None)
        cases[name] = verify_case(variant, found[0], read, prediction)
    transfer = verify_case(args.transfer / "active", heldout[0], read, verification)
    controls = {}
    for name in VARIANTS:
        variant = args.control_variants / name
        fields = {FLAG: 1} if name == "mixed" else {}
        prediction = predict_case(args.discovery / "base", variant, *found, grid, fields=fields)
        controls[name] = verify_case(variant, found[0], read, prediction)
    geometry = grid.gridinfo_at_tilename(TILE).bits[BlockType.CLB_IO_CLK]
    frame, word, bit = coordinate(FLAG)
    minor, offset = int(frame, 16) - geometry.base_address, word - geometry.offset
    if not 0 <= minor < geometry.frames or not 0 <= offset < geometry.words:
        raise ValueError("The shared XADC control bit falls outside the monitor tile")
    result = {**TOOL, "status": "controlled-xadc-input-profile-verified",
              "scope": "Idle, individually driven, mixed, tied DEN and clock-only XADC controls at XADC_X0Y0",
              "tile": TILE, "fixed_site_pips": sorted(pip for pip in found[1] if pip.startswith(TILE + "/")),
              "cases": cases, "dclk_only_added_site_pip": DCLK_PIP, "independent_den_transfer": transfer,
              "static_and_mixed_cases": controls, "activity_position": FLAG, "activity_value_for_live_control": 1,
              "feature": "MONITOR_BOT.XADC.CONTROL_ACTIVE", "feature_token": f"{minor:02d}_{32 * offset + bit}",
              "controlled_frame_masks": compact_masks([coordinate(FLAG)]), "no_direct_bits_in_scope": names,
              "presence_evidence_sha256": digest(args.presence_evidence),
              "convstclk_polarity_evidence_sha256": digest(args.convstclk_inversion),
              "predictions_sha256": digest(args.predictions), "verifier_sha256": digest(Path(__file__))}
    print(json_text(result), end="")


if __name__ == "__main__":
    main()
