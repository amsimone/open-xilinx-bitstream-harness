#!/usr/bin/env python3
"""Verify the sealed upper-region transfer of the PHASER_IN output clock source."""

import argparse
import csv
from functools import partial
import json
from pathlib import Path
import re

from compare_fasm_replay import coordinate
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


CASES = {"freq_source": "FREQ_REF", "phase_source": "PHASE_REF", "memory_source": "MEM_REF"}


def sweep(run, site, read):
    with (run / "settings.tsv").open() as table:
        rows = {row["case"]: row for row in csv.DictReader(table, delimiter="\t")}
    for case, value in CASES.items():
        if rows.get(case, {}).get("status") != "generated" or rows[case]["settings"] != f"OUTPUT_CLK_SRC {value}":
            raise ValueError(f"The {case} control was not generated with OUTPUT_CLK_SRC {value} in {run}")
    if rows.get("base", {}).get("status") != "generated":
        raise ValueError(f"The baseline image is missing in {run}")
    log = (run / "vivado.log").read_text()
    if not re.search(rf"-tclargs \S+ controls\.tsv {site} PHASER_IN_PHY", log):
        raise ValueError(f"Expected the PHASER_IN_PHY sweep at {site} in {run}")
    default = re.search(r"^OUTPUT_CLK_SRC\s+string\s+\S+\s+(\S+)$", (run / "properties.rpt").read_text(), re.MULTILINE)
    if default is None or default[1] != "FREQ_REF":
        raise ValueError(f"Expected the FREQ_REF output source in the baseline at {run}")
    base = read(run / "base.bit")
    deltas = {case: to_absolute(changes(base, read(run / f"{case}.bit"))) for case in CASES}
    # The report only names the default. The images must also show it: the explicit FREQ_REF case has to
    # reproduce the baseline exactly, otherwise the baseline image used another source.
    if deltas["freq_source"]:
        raise ValueError(f"The explicit FREQ_REF case differs from the baseline image in {run}")
    encoded = {case: {key[9:]: value for key, value in delta.items()} for case, delta in deltas.items()}
    if (encoded["phase_source"] != {"037_22": 0} or encoded["memory_source"] != {"037_22": 0, "037_25": 1}
            or len({key[:8] for delta in deltas.values() for key in delta}) != 1):
        raise ValueError(f"The PHASE_REF and MEM_REF changes do not match the recorded encoding in {run}")
    return deltas


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("lower", "upper", "predictions"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    database = xc7target.database(args.openxc7)
    read = partial(read_stream, args.openxc7, database / PART / "part.yaml")
    plan = json.loads(args.predictions.read_text())
    lower = sweep(args.lower, "PHASER_IN_PHY_X1Y0", read)
    upper = sweep(args.upper, "PHASER_IN_PHY_X1Y4", read)
    if plan["part"] != PART or lower != plan["lower_signed_deltas"]:
        raise ValueError("The lower PHASER output source sweep differs from the sealed source profile")
    for case, delta in lower.items():
        translated = {f"{int(key[:8], 16) - 0x400000:08x}{key[8:]}": value for key, value in delta.items()}
        if plan["upper_predicted_signed_deltas"][case] != translated or upper[case] != translated:
            raise ValueError(f"The upper PHASER output source did not match its sealed prediction for {case}")
    positions = {coordinate(key) for region in (lower, upper) for delta in region.values() for key in delta}
    result = {**TOOL, "status": "controlled-phaser-output-source-transferred", "positions": len(positions),
              "scope": ("PHASER_IN OUTPUT_CLK_SRC FREQ_REF, PHASE_REF and MEM_REF with fixed placement and routes, "
                        "measured at PHASER_IN_PHY_X1Y0 and transferred to PHASER_IN_PHY_X1Y4"),
              "encoding": {"PHASE_REF": "clear word 37 bit 22", "MEM_REF": "clear word 37 bit 22 and set word 37 bit 25",
                           "FREQ_REF": "default"},
              "predictions_sha256": digest(args.predictions),
              "lower_controls_sha256": digest(args.lower / "controls.tsv"),
              "upper_controls_sha256": digest(args.upper / "controls.tsv"),
              "controlled_frame_masks": compact_masks(positions),
              "lower_signed_deltas": lower, "upper_signed_deltas": upper,
              "bitstreams_sha256": {f"{region}/{case}": digest(run / f"{case}.bit")
                                    for region, run in (("lower", args.lower), ("upper", args.upper))
                                    for case in ("base", *CASES)}}
    print(json_text(result), end="")


if __name__ == "__main__":
    main()
