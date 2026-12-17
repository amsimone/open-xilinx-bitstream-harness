#!/usr/bin/env python3
"""Verify a left FAN1 continuation into a live BRAM write-enable pin."""

import argparse
import json
from pathlib import Path

from prjxray.db import Database

from lut_bank import PART, digest
from slicem_wide_ram import json_text, read_stream
from verify_constant_route_detours import verified_choices, verify
from verify_imux_bank import changed_fields
from verify_io_differential_slots import to_absolute
import xc7target


TERMINAL = "INT_L_X6Y12/INT_L.FAN_ALT1->>FAN_L1"
CONTINUATION = "BRAM_L_X6Y10/BRAM_L.BRAM_FAN1_2->BRAM_FIFO36_WEBWEU4"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("predict", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()

    run = args.run
    database = xc7target.database(args.openxc7)
    part = database / PART / "part.yaml"
    grid = Database(database, PART).grid()
    old, new = (set((run / f"{label}-pips.txt").read_text().splitlines()) for label in ("baseline", "dynamic"))
    dynamic = run / "dynamic-selected-net.txt"
    selected = set(dynamic.read_text().splitlines())
    shared = {TERMINAL, CONTINUATION}
    if not shared <= old & new & selected:
        raise ValueError("Both routes must retain the same physical terminal and BRAM continuation")
    added, removed = new - old, old - new
    supply = "INT_L_X6Y12/INT_L.VCC_WIRE->>FAN_ALT1"
    if supply not in removed or not any(pip.endswith("->>FAN_ALT1") for pip in added & selected):
        raise ValueError("The selected dynamic net did not replace the supply at the terminal")

    baseline = read_stream(args.openxc7, part, args.reference)
    delta, lut_changes = changed_fields(grid, baseline, old, new)
    if lut_changes or not delta:
        raise ValueError("The continuation control must produce a nonempty routing-only change")
    prediction = {"added_pips": sorted(added), "removed_pips": sorted(removed),
                  "shared_terminal_pips": sorted(shared), "signed_frame_delta": to_absolute(delta)}
    sealed = run / "predictions.json"
    if args.phase == "predict":
        with sealed.open("x") as output:
            output.write(json_text(prediction))
        return
    if json.loads(sealed.read_text()) != prediction:
        raise ValueError("The sealed BRAM route prediction changed")
    named, implicit = verified_choices(grid, delta, added)
    prediction.update(named_mux_choices=named, implicit_mux_choices=implicit)
    record = verify(run, args.reference, args.openxc7, part, baseline, prediction)
    record.update(scope="Dynamic control of RAMB36E1 WEBWE[4] using the same left FAN1 continuation as the VCC baseline",
                  shared_terminal_pips=prediction["shared_terminal_pips"], dynamic_net_pips_sha256=digest(dynamic),
                  native_route_driver_sha256=digest(Path(__file__).with_name("bram_fan1_dynamic_control.tcl")),
                  driver_sha256=digest(Path(__file__)))
    print(json_text(record), end="")


if __name__ == "__main__":
    main()
