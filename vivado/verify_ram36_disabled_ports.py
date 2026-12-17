#!/usr/bin/env python3
"""Verify width zero on inactive RAMB36E1 read and write ports."""

import argparse
import json
from pathlib import Path

from prjxray.db import Database

from compare_fasm_replay import route_counts
from lut_bank import digest, PART
from ram36_output_bank import selected_sites, site_inventory, source_text
from ram36_width_bank import BASE, verify_matrix, verify_xray, write_matrix
from slicem_wide_ram import json_text, read_stream, TOOL
from verify_io_differential_slots import changes, shared_fields, to_absolute
from verify_ram_reference import compact_masks
import xc7target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "predict", "verify"))
    parser.add_argument("inventory", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    db = xc7target.database(args.openxc7)
    part = db / PART / "part.yaml"
    database = Database(str(db), PART)
    sites = selected_sites(site_inventory(args.inventory, database), None)
    left, right = sites
    ports = {left: "A", right: "B"}
    controls = {"width36": dict.fromkeys(sites, BASE),
                "read_unused": {left: (0, 36, 36, 36), right: (36, 36, 0, 36)},
                "write_unused": {left: (36, 0, 36, 36), right: (36, 36, 36, 0)}}
    heldout = {"both_unused": {left: (0, 0, 36, 36), right: (36, 36, 0, 0)}}
    run = args.run
    if args.phase == "prepare":
        run.mkdir()
        (run / "bank.v").write_text(source_text(sites, shared_narrow_inputs=True, inactive_ports=ports))
        write_matrix(run / "widths.tsv", controls)
        write_matrix(run / "heldouts.tsv", heldout)
        return
    verify_matrix(run / "widths.tsv", controls)
    verify_matrix(run / "settings.tsv", controls)
    verify_matrix(run / "heldouts.tsv", heldout)

    def read(case):
        return read_stream(args.openxc7, part, run / f"{case}.bit")

    baseline = read("width36")
    windows = [window for _, window in sites.values()]
    wanted = {}
    sources = {}
    for case, widths in controls.items():
        bits = read(case)
        verify_xray(database, sites, widths, bits)
        delta = changes(baseline, bits)
        if shared_fields(delta, windows) or wanted.keys() & delta.keys():
            raise ValueError(f"Unexpected disabled RAM width changes in {case}")
        wanted.update(delta)
        sources[case] = digest(run / f"{case}.bit")
    prediction = {**TOOL, "part_yaml_sha256": digest(part), "site_inventory_sha256": digest(args.inventory),
                  "scope": "Width zero for unused read and write directions of two fixed TDP sites",
                  "inactive_port_by_site": ports, "source_sha256": digest(run / "bank.v"),
                  "checkpoint_sha256": digest(run / "reference.dcp"), "route_counts": route_counts(run / "route-status.rpt"),
                  "driver_sha256": digest(Path(__file__).with_name("sweep_hardblock_attributes.tcl")),
                  "control_matrix_sha256": digest(run / "widths.tsv"), "heldout_matrix_sha256": digest(run / "heldouts.tsv"),
                  "control_bitstreams_sha256": sources, "held_out_changes": to_absolute(wanted)}
    manifest = run / "disabled-ports-predictions.json"
    if args.phase == "predict":
        with manifest.open("x") as output:
            output.write(json_text(prediction))
        return
    if json.loads(manifest.read_text()) != prediction:
        raise ValueError("Saved disabled RAM port predictions changed")
    effective = run / "heldout" / "settings.tsv"
    verify_matrix(effective, heldout)
    bits = read("both_unused")
    verify_xray(database, sites, heldout["both_unused"], bits)
    if changes(baseline, bits) != wanted:
        raise ValueError("Complete frame data differs for the combined disabled RAM ports")
    record = {**prediction, "status": "controlled-ram36-disabled-ports-verified",
              "prediction_sha256": digest(manifest), "effective_heldout_matrix_sha256": digest(effective),
              "held_out_bitstream_sha256": digest(run / "both_unused.bit"),
              "positions": len(wanted), "controlled_frame_masks": compact_masks(wanted)}
    (run / "disabled-ports-verification.json").write_text(json_text(record))
    print(f"Verified the combined disabled read and write case across {len(wanted)} positions")


if __name__ == "__main__":
    main()
