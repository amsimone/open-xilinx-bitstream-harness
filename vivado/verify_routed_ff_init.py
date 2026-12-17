#!/usr/bin/env python3
"""Apply measured INIT, clock, or reset-value roles to an open build."""

import argparse
from collections import Counter
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import coordinate, position
from ff_init_bank import BELS, slot
from lut_bank import PART, digest
from verify_lut_bank import relative_coordinate
from verify_lut_sweep import decode_bits
import xc7target


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def binary_param(cell, name):
    value = cell["parameters"].get(name, "0").strip()
    if not value or set(value) - {"0", "1", "x", "z"}:
        raise ValueError(f"Invalid packed FF parameter for {name}")
    numeric = int(value, 2) if set(value) <= {"0", "1"} else 0
    if numeric not in {0, 1}:
        raise ValueError(f"Expected a single-bit packed FF parameter for {name}")
    return numeric


def controls(cell, primitive, index, reset):
    if reset:
        yield "reset_value", str(index), int(primitive.startswith("FDSE"))
    else:
        yield "init", f"init_{index:02d}", binary_param(cell, "INIT")
        clock_inverted = int(primitive == "FDRE_1" or binary_param(cell, "IS_CLK_INVERTED"))
        yield "clock_inverted", f"clock_inverted_{index // len(BELS):02d}", clock_inverted


def predict(build, part, model_path):
    model = json.loads(model_path.read_text())
    reset = model["status"] == "controlled-ff-reset-extracted"
    if model["part"] != PART or not (reset or model["status"] == "controlled-ff-init-extracted"):
        raise ValueError("Expected an accepted Basys 3 FF control model")
    report_path = build / "build-ledger.json"
    ledger = json.loads(report_path.read_text())
    routed = build / "routed.json"
    if ledger["build"]["part"] != PART or ledger["artifacts_sha256"]["routed.json"] != digest(routed):
        raise ValueError("The placed design does not match the Basys 3 build ledger")

    grid = Database(str(part.parent.parent), PART).grid()
    tiles = {site: name for name in grid.tiles() for site in grid.gridinfo_at_tilename(name).sites
             if site.startswith("SLICE_")}
    assignments = {}
    values_by_role = Counter()
    primitives = {"FDRE", "FDRE_1", "FDSE", "FDSE_1"} if reset else {"FDRE", "FDRE_1"}
    modules = json.loads(routed.read_text())["modules"]
    for module in modules.values():
        for cell_name, cell in module["cells"].items():
            attributes = cell["attributes"]
            primitive = attributes.get("X_ORIG_TYPE")
            if cell["type"] != "SLICE_FFX" or primitive not in primitives:
                continue
            site, bel = attributes["NEXTPNR_BEL"].split("/")
            info = grid.gridinfo_at_tilename(tiles[site])
            geometry = info.bits[BlockType.CLB_IO_CLK]
            index = slot(site, bel)
            for name, template, value in controls(cell, primitive, index, reset):
                minor, word, bit, positive = relative_coordinate(model["templates"][info.tile_type][template])
                coord = position((f"{geometry.base_address + minor:08x}", geometry.offset + word, bit))
                if coord in assignments:
                    previous = assignments[coord]
                    if name != "clock_inverted" or previous["site"] != site or previous["logical_value"] != value:
                        raise ValueError(f"Inconsistent FDRE controls at frame position {coord}")
                    continue
                assignments[coord] = {
                    "cell": cell_name, "site": site, "role": name, "logical_value": value,
                    "value": positive if value else 1 - positive,
                }
                values_by_role[f"{name}_{value}"] += 1
    if not assignments:
        raise ValueError("Expected placed FF cells covered by the model in the open build")
    scope = ("Reset value of placed FDRE and FDSE cells in the routed build" if reset else
             "All placed FDRE and FDRE_1 INIT and shared clock polarity roles in the routed build")
    return {
        "part": PART, "build_top": ledger["build"]["top"], "build_seed": ledger["build"]["seed"],
        "scope": scope,
        "positions": len(assignments), "positions_by_logical_value": values_by_role,
        "model_sha256": digest(model_path), "build_ledger_sha256": digest(report_path),
        "routed_design_sha256": digest(routed),
        "expected_open_bitstream_sha256": ledger["artifacts_sha256"]["design.bit"],
        "frame_decoder_part_yaml_sha256": digest(part), "assignments": assignments,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("predict", "verify"))
    parser.add_argument("build", type=Path)
    parser.add_argument("model", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--vivado", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    report = predict(args.build, part, args.model)
    prediction = args.output / "prediction.json"
    if args.phase == "predict":
        args.output.mkdir()
        write_json(prediction, report)
        print(f"Predicted {report['positions']} FF control positions")
        return
    if report != json.loads(prediction.read_text()):
        raise ValueError("FF prediction inputs or assignments changed")
    targets = {"open": args.build / "design.bit"}
    if args.vivado:
        targets["vivado"] = args.vivado
    hashes = {name: digest(stream) for name, stream in targets.items()}
    if hashes["open"] != report["expected_open_bitstream_sha256"]:
        raise ValueError("Open bitstream does not match the build ledger")
    bitread = args.openxc7 / "bin/bitread"
    for name, stream in targets.items():
        data = decode_bits(bitread, part, stream)
        errors = [coord for coord, assign in report["assignments"].items()
                  if (coordinate(coord) in data) != bool(assign["value"])]
        if errors:
            raise ValueError(f"{name} differs at {len(errors)} FF positions, including {', '.join(errors[:6])}")
    del report["assignments"]
    report.update(result="all-predicted-set-and-clear-positions-matched",
                  prediction_sha256=digest(prediction), bitstreams_sha256=hashes)
    write_json(args.output / "verification.json", report)
    print(f"Verified {report['positions']} FF positions in {len(targets)} bitstreams")


if __name__ == "__main__":
    main()
