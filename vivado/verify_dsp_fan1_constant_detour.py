#!/usr/bin/env python3
"""Verify an INT FAN1 supply route to a DSP48E1 D21 pin."""

import argparse
import json
from pathlib import Path

from prjxray.db import Database

from lut_bank import PART
from slicem_wide_ram import json_text, read_stream
from verify_constant_route_detours import verify
from verify_directed_routes import pip_assignment
from verify_io_differential_slots import to_absolute
import xc7target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("predict", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--dsp-tile", default="DSP_R_X9Y145")
    parser.add_argument("--int-tile", default="INT_R_X9Y146")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    database = xc7target.database(args.openxc7)
    part = database / PART / "part.yaml"
    grid = Database(database, PART).grid()
    baseline = read_stream(args.openxc7, part, args.reference)
    dsp_type = grid.gridinfo_at_tilename(args.dsp_tile).tile_type
    int_type = grid.gridinfo_at_tilename(args.int_tile).tile_type
    if (dsp_type, int_type) not in {("DSP_L", "INT_L"), ("DSP_R", "INT_R")}:
        raise ValueError("Expected a DSP tile and an INT tile with the same orientation")
    side = dsp_type[-1]
    terminal = "FAN_L1" if side == "L" else "FAN1"
    old = f"{args.dsp_tile}/{dsp_type}.DSP_VCC_{side}->>DSP_1_D21"
    continuation = f"{args.dsp_tile}/{dsp_type}.DSP_FAN1_1->DSP_1_D21"
    _, field = pip_assignment(grid, old)
    if len(field) != 1 or any(not bit or coord not in baseline for coord, bit in field.items()):
        raise ValueError("Expected the active DSP-local VCC field for D21")
    prediction = {
        "removed_pips": [old.replace("->>", "->")],
        "added_pips": [f"{args.int_tile}/{int_type}.VCC_WIRE->>FAN_ALT1",
                       f"{args.int_tile}/{int_type}.FAN_ALT1->>{terminal}", continuation],
        "signed_frame_delta": to_absolute(dict.fromkeys(field, 0)), "named_mux_choices": [],
        "implicit_mux_choices": [{"tile": args.int_tile, "feature": f"{int_type}.{terminal}.FAN_ALT1"}],
    }
    sealed = args.run / "predictions.json"
    if args.phase == "predict":
        sealed.write_text(json_text(prediction))
        return
    if json.loads(sealed.read_text()) != prediction:
        raise ValueError("The sealed DSP route prediction changed")
    record = verify(args.run, args.reference, args.openxc7, part, baseline, prediction)
    record.update(status="controlled-routing-implicit-verified", scope=f"{int_type} FAN1 carrying VCC to the upper DSP D21 pin",
                  tested_continuation=continuation)
    print(json_text(record), end="")


if __name__ == "__main__":
    main()
