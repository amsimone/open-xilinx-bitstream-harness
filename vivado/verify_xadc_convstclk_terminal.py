#!/usr/bin/env python3
"""Verify the fixed XADC conversion-clock terminal in legal native designs."""

import argparse
import json
from pathlib import Path

from compare_fasm_replay import coordinate, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_xadc_presence import GROUND_CLOCK
import xc7target


TERMINAL = "MONITOR_BOT_X46Y79/MONITOR_BOT.MONITOR_CLK1_1->MONITOR_CONVSTCLK"
FEATURE = "MONITOR_BOT.MONITOR_CONVSTCLK.MONITOR_CLK1_1"
EXPLICIT_GROUND_PATH = {
    "INT_L_X18Y76/INT_L.VCC_WIRE->>FAN_ALT5",
    "INT_L_X18Y76/INT_L.FAN_ALT5->>FAN_BOUNCE5",
    GROUND_CLOCK,
}


def snapshot(run):
    pips, cells, image = (run / name for name in ("pips.tsv", "cells.tsv", "reference.bit"))
    return {"source_sha256": digest(run / "probe.v"), "reference_bitstream_sha256": digest(image),
            "routed_pips_sha256": digest(pips), "placed_cells_sha256": digest(cells),
            "route_counts": route_counts(run / "route-status.rpt")}


def removals(before, after, name):
    original, remaining = (set((case / name).read_text().splitlines()) for case in (before, after))
    if not remaining <= original:
        raise ValueError(f"Removing the XADC changed unrelated entries in {name} at {before}")
    return original - remaining


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("bare_pair", "clocked_present", "clocked_absent", "predictions", "presence", "activity"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    plan = json.loads(args.predictions.read_text())
    presence = json.loads(args.presence.read_text())
    activity = json.loads(args.activity.read_text())
    if (plan["part"] != PART or plan["monitored_clock_terminal"] != TERMINAL
            or presence["part"] != PART or presence["status"] != "controlled-xadc-presence-verified"
            or activity["part"] != PART or activity["status"] != "controlled-xadc-input-profile-verified"
            or TERMINAL not in activity["fixed_site_pips"]
            or digest(args.presence) != activity["presence_evidence_sha256"]):
        raise ValueError("Unexpected XADC conversion-clock evidence")
    bare_present, bare_absent = (args.bare_pair / label for label in ("present", "base"))
    clocked_present, clocked_absent = args.clocked_present, args.clocked_absent
    cases = {"bare_present": bare_present, "bare_absent": bare_absent,
             "clocked_present": clocked_present, "clocked_absent": clocked_absent}
    facts = {label: snapshot(directory) for label, directory in cases.items()}
    if (facts["clocked_absent"]["source_sha256"] != plan["clocked_absent_source_sha256"]
            or any(facts[label]["reference_bitstream_sha256"] != recorded
                   for label, recorded in plan["reference_bitstreams_sha256"].items())
            or any(facts[f"bare_{label}"]["routed_pips_sha256"] != presence["heldout"][name]["routed_pips_sha256"]
                   for label, name in (("present", "present"), ("absent", "base")))
            or facts["clocked_present"]["reference_bitstream_sha256"] != activity["cases"]["CONVSTCLK"]["base_sha256"]):
        raise ValueError("The XADC reference artifacts differ from the sealed comparisons")
    removed_cells = {"GND_1\t\t\tGND", "monitor\tXADC_X0Y0\tXADC.XADC\tXADC"}
    added_bare = removals(bare_present, bare_absent, "pips.tsv")
    added_clocked = removals(clocked_present, clocked_absent, "pips.tsv")
    if (removals(clocked_present, clocked_absent, "cells.tsv") != removed_cells
            or added_bare & (EXPLICIT_GROUND_PATH | {TERMINAL})
            or added_clocked != added_bare | EXPLICIT_GROUND_PATH | {TERMINAL}):
        raise ValueError("The native XADC pairs do not isolate the explicit conversion-clock terminal")
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    images = {label: read_stream(args.openxc7, part, directory / "reference.bit") for label, directory in cases.items()}
    bare_delta = to_absolute(changes(images["bare_absent"], images["bare_present"]))
    clocked_delta = to_absolute(changes(images["clocked_present"], images["clocked_absent"]))
    if (bare_delta != presence["signed_presence_delta"] or bare_delta != plan["bare_addition_signed_delta"]
            or clocked_delta != plan["predicted_clocked_removal_signed_delta"]
            or clocked_delta != {key: 1 - value for key, value in bare_delta.items()}):
        raise ValueError("The complete clocked XADC frame difference disagrees with the sealed removal prediction")
    control = activity["cases"]["CONVSTCLK"]
    extra = set(control["complete_signed_delta"]) - set(control["surrounding_delta"])
    if (len(extra) != 1 or activity["activity_position"] in extra
            or coordinate(activity["activity_position"]) in images["clocked_present"]):
        raise ValueError("Unexpected change in the isolated active conversion-clock control")
    print(json_text({**TOOL, "status": "controlled-xadc-input-routes-verified",
                     "scope": "Fixed conversion clock terminal in the legal idle and driven XADC profiles",
                     "tile": TERMINAL.split("/", 1)[0], "no_direct_bits_in_scope": [FEATURE],
                     "monitored_clock_terminal": TERMINAL,
                     "explicit_ground_path": sorted(EXPLICIT_GROUND_PATH), "native_references": facts,
                     "complete_clocked_removal_delta": clocked_delta, "bare_addition_delta": bare_delta,
                     "driven_clock_signed_delta": control["complete_signed_delta"],
                     "presence_evidence_sha256": digest(args.presence), "activity_evidence_sha256": digest(args.activity),
                     "predictions_sha256": digest(args.predictions), "verifier_sha256": digest(Path(__file__))}), end="")


if __name__ == "__main__":
    main()
