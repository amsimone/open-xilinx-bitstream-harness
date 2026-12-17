#!/usr/bin/env python3
"""Compare a routed OpenXC7 RAM width fixture with its Vivado reference."""

import argparse
import csv
import json
from pathlib import Path
import sys

from prjxray.db import Database
from prjxray.grid_types import BlockType

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vivado"))

from lut_bank import digest, PART
from ram36_width_bank import FIELDS
from slicem_wide_ram import read_stream
from transfer_io_differential_slots import relative
from verify_io_differential_slots import relative_fields
import xc7target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("model", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("case")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    db = xc7target.database(args.openxc7)
    part = db / PART / "part.yaml"
    model = json.loads(args.model.read_text())
    reference = args.reference / f"{args.case}.bit"
    if (model["part"] != PART or model["status"] != "controlled-ram36-width-extracted"
            or model["part_yaml_sha256"] != digest(part) or model["bitstreams_sha256"].get(args.case) != digest(reference)):
        raise ValueError("Expected the original verified RAM width pilot reference")
    matrix = args.reference / "heldouts.tsv"
    if model["heldout_matrix_sha256"] != digest(matrix):
        raise ValueError("The reference RAM width matrix changed")
    with matrix.open() as source:
        settings = {row["site"]: tuple(int(row[field]) for field in FIELDS)
                    for row in csv.DictReader(source, delimiter="\t") if row["case"] == args.case}

    routed = json.loads((args.build / "routed.json").read_text())
    module, = routed["modules"].values()
    actual = {cell["attributes"]["NEXTPNR_BEL"].split("/", 1)[0]:
              tuple(int(cell["parameters"][field], 2) for field in FIELDS)
              for cell in module["cells"].values() if cell["type"] == "RAMB36E1_RAMB36E1"}
    if not settings or actual != settings:
        raise ValueError("The OpenXC7 build uses different RAM sites or width settings")
    open_bitstream = args.build / "design.bit"
    observed = dict.fromkeys(read_stream(args.openxc7, part, open_bitstream), 1)
    expected = dict.fromkeys(read_stream(args.openxc7, part, reference), 1)
    grid = Database(str(db), PART).grid()
    roles_checked = 0
    for tile in grid.tiles():
        info = grid.gridinfo_at_tilename(tile)
        if not info.sites.keys() & settings.keys():
            continue
        role_sets = [relative(fields) for fields in model["relative_assignments"][info.tile_type].values()]
        roles = set().union(*role_sets)
        window = info.bits[BlockType.CLB_IO_CLK]
        actual_fields = relative_fields(observed, window).keys() & roles
        expected_fields = relative_fields(expected, window).keys() & roles
        if actual_fields != expected_fields:
            raise ValueError(f"The open RAM width configuration differs at {tile}")
        roles_checked += len(roles)
    if roles_checked != model["positions"]:
        raise ValueError("RAM width verification did not cover the scoped positions")
    for payload in args.build.glob("encoder.*/project.bin"):
        if (payload.parent / "artifacts.sha256").is_file() and digest(payload) == digest(payload.with_name("reference.bin")):
            break
    else:
        raise ValueError("Missing an exact Rust payload comparison for the RAM width build")
    print(json.dumps({"part": PART, "case": args.case, "sites": sorted(settings),
                      "positions_checked": roles_checked, "status": "absolute-ram-width-fields-match",
                      "model_sha256": digest(args.model), "vivado_bitstream_sha256": digest(reference),
                      "open_bitstream_sha256": digest(open_bitstream), "project_encoder_payload_sha256": digest(payload),
                      "source_sha256": digest(args.build / "source.v"),
                      "constraints_sha256": digest(args.build / "constraints.xdc"),
                      "routed_sha256": digest(args.build / "routed.json"),
                      "feature_ledger_sha256": digest(args.build / "feature-ledger.tsv")}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
