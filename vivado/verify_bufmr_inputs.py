#!/usr/bin/env python3
"""Verify complete rows for the fabric inputs of the BUFMRs in independent designs.

Project X-Ray 8d6875c lists one position for each HCLK_CMT_BUFMR_INP<n>.HCLK_CMT_MUX_CLKINT_<k> row. The runs of
verify_upstream_clock_io.py show three more. prepare saves the completed rows and what each design must set and clear
before Vivado runs. Vivado chooses the fabric input, so each design has one prediction per possible choice.
"""

import argparse
import json
from pathlib import Path
import re

from compare_fasm_replay import coordinate, route_counts
from slicem_wide_ram import PART, TOOL, digest, json_text, read_stream
from verify_icap_sites import provenance
from verify_ram_reference import compact_masks
from verify_upstream_update import absolute, database, rows
import xc7target

HERE = Path(__file__).resolve().parent
SOURCES = ("bufmr_input_probe.v", "bufmr_input_probe.tcl")
SELECTED = {0: ["26_188", "29_194"], 1: ["26_187", "27_186"]}  # the BUFMR takes a fabric input
USED = {0: ["26_174"], 1: ["27_174"]}  # the fabric input is in use
CROSSPOINT = {(0, 0): ["26_191"], (0, 1): ["27_191"], (1, 0): ["27_189"], (1, 1): ["26_190"]}  # upstream's position
PAD = {0: ["28_194"], 1: ["26_186"]}  # upstream's CCIO0 and CCIO3 rows
# L12 reaches CCIO0 or CCIO3 depending on the pad; these pairs route on dedicated paths.
PADS = {(0, 0): ("L17", "N17"), (0, 2): ("A16", "C16"), (1, 0): ("W5", "W7")}
ROWS = {f"HCLK_CMT_BUFMR_INP{n}.HCLK_CMT_MUX_CLKINT_{k}": sorted(CROSSPOINT[n, k] + SELECTED[n] + USED[k])
        for n in (0, 1) for k in (0, 1)}


def names(column, region):
    side, x, suffix = ("L", 106, "_L") if column else ("R", 8, "")
    return (f"HCLK_CMT{suffix}_X{x}Y{26 + 52 * region}", f"CMT_TOP_{side}_LOWER_T_X{x}Y{18 + 52 * region}",
            f"CMT_TOP_{side}_UPPER_B_X{x}Y{31 + 52 * region}")


def plan(repository, revision):
    grid = json.loads(database(repository, revision, "xc7a50t/tilegrid.json"))
    for kind in ("HCLK_CMT", "HCLK_CMT_L"):
        table = rows(repository, revision, kind)
        for (n, k), tokens in CROSSPOINT.items():
            if table[f"HCLK_CMT_BUFMR_INP{n}.HCLK_CMT_MUX_CLKINT_{k}"] != tokens:
                raise ValueError("The database rows changed")
    everything = {token for group in (SELECTED, USED, CROSSPOINT, PAD) for tokens in group.values() for token in tokens}
    designs = {}
    for (column, region), pads in PADS.items():
        tile = names(column, region)[0]
        for fabric in range(1, 4):
            choices = {}
            for first in (0, 1):
                for second in (0, 1):
                    if fabric == 3 and first == second:
                        continue
                    chosen = {n: k for n, k in enumerate((first, second)) if fabric >> n & 1}
                    present = {token for n, k in chosen.items() for token in ROWS[f"HCLK_CMT_BUFMR_INP{n}.HCLK_CMT_MUX_CLKINT_{k}"]}
                    present |= {token for n in (0, 1) if n not in chosen for token in PAD[n]}
                    choices[" ".join(f"{n}:{k}" for n, k in chosen.items())] = absolute(
                        grid[tile], [token if token in present else f"!{token}" for token in sorted(everything)])
            designs[f"x{column}y{region}-{fabric}"] = {"arguments": [column, region, fabric, *pads], "tile": tile, "choices": choices}
    return json.loads(json_text({"part": PART, "database_revision": revision, "rows": ROWS, "designs": designs,
                                 "drivers_sha256": {name: digest(HERE / name) for name in SOURCES}}))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("phase", choices=("prepare", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    expected, saved = plan(args.repository, args.revision), args.run / "predictions.json"
    if args.phase == "prepare":
        args.run.mkdir()
        saved.write_text(json_text(expected))
        for design, entry in expected["designs"].items():
            (args.run / design).mkdir()
            (args.run / design / "arguments").write_text(" ".join(map(str, entry["arguments"])) + "\n")
        return
    if json.loads(saved.read_text()) != expected:
        raise ValueError("The predictions or the drivers changed")
    layout, designs, seen, wrong = xc7target.part_yaml(args.openxc7), {}, {}, {}
    for design, entry in expected["designs"].items():
        folder = args.run / design
        if "SW Build 6713330 " not in (folder / "native.log").read_text():
            raise ValueError(f"{design} was built with another Vivado")
        pips = (folder / "reference-pips.tsv").read_text()
        found = {n: (source, k) for n, source, k in
                 ((int(n), source, int(k)) for source, k, n in
                  re.findall(rf"{entry['tile']}/\S*\.HCLK_CMT_(MUX_CLKINT_|CCIO)(\d)->>HCLK_CMT_BUFMR_INP(\d)\n", pips))}
        for n in (0, 1):
            if found[n][0] != ("MUX_CLKINT_" if entry["arguments"][2] >> n & 1 else "CCIO"):
                raise ValueError(f"{design} BUFMR {n} uses {found[n]}")
        choice = " ".join(f"{n}:{k}" for n, (source, k) in sorted(found.items()) if source != "CCIO")
        bits = read_stream(args.openxc7, layout, folder / "reference.bit")
        observed = {key: int(coordinate(key) in bits) for key in entry["choices"][choice]}
        for key, value in observed.items():
            seen.setdefault(key, set()).add(value)
        mismatches = {key: value for key, value in observed.items() if value != entry["choices"][choice][key]}
        if mismatches:
            wrong[design] = mismatches
        designs[design] = {"tile": entry["tile"], "fabric_inputs": choice, "positions_checked": len(observed), "mismatches": mismatches,
                           "route_counts": route_counts(folder / "reference-route.rpt"),
                           "bitstream_sha256": digest(folder / "reference.bit"), "checkpoint_sha256": digest(folder / "reference.dcp")}
    print(json_text({**TOOL, "status": "controlled-bufmr-inputs-verified" if not wrong else "bufmr-inputs-differ",
                     "scope": "Fabric and clock-pad inputs of both BUFMRs in three clock regions, on Vivado's own routes. Vivado only.",
                     "database_revision": args.revision, "tile_types": ["HCLK_CMT", "HCLK_CMT_L"], "source_features": ROWS,
                     "predictions_sha256": digest(saved), "drivers_sha256": expected["drivers_sha256"],
                     **provenance(args.openxc7, layout), "prediction_failures": wrong, "designs": designs,
                     "controlled_frame_masks": compact_masks({coordinate(k) for k, v in seen.items() if len(v) == 2})}), end="")


if __name__ == "__main__":
    main()
