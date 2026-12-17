#!/usr/bin/env python3
"""Apply the measured LUT6 map to real open builds with permuted pins."""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from lut_bank import PART, ROLE_BITS, digest
from verify_lut_bank import relative_coordinate, site_slot
from verify_lut_sweep import decode_bits
import xc7target


def pin_sources(logic_cell, synthesized):
    actual = logic_cell["physical_input_pins"]
    inputs = synthesized["connections"]
    names = [f"I{i}" for i in range(6)]
    physical_pins = {}
    aliases = defaultdict(set)
    for group, pin in actual.items():
        names_in_group = group.split()
        nets = {tuple(inputs[name]) for name in names_in_group}
        physical_index = int(pin.removeprefix("A")) - 1
        if not 0 <= physical_index < 6 or len(nets) != 1:
            raise ValueError(f"Invalid pin assignment in {logic_cell['cell']}")
        net, = nets
        for name in names_in_group:
            if name in physical_pins:
                raise ValueError(f"Multiple physical mappings for {logic_cell['cell']}/{name}")
            physical_pins[name] = physical_index
        aliases[net].add(physical_index)
    sources = []
    for name in names:
        value, = inputs[name]
        if name in physical_pins:
            sources.append(("physical", physical_pins[name]))
        elif value in {"0", "1"}:
            sources.append(("constant", int(value)))
        else:
            pin, = aliases[(value,)]
            sources.append(("physical", pin))
    return sources


def predict(args, part):
    run = args.output
    model = json.loads(args.model.read_text())
    if model["part"] != PART or model["status"] != "lut-init-bank-extracted":
        raise ValueError("Expected an accepted Basys 3 LUT6 extraction model")
    build_report = args.build / "build-ledger.json"
    synopsis = json.loads(build_report.read_text())
    synthesized_path = args.build / "synthesized.json"
    if synopsis["artifacts_sha256"]["synthesized.json"] != digest(synthesized_path):
        raise ValueError("Synthesis data differs from the build ledger")
    synthesis = json.loads(synthesized_path.read_text())["modules"][synopsis["build"]["top"]]["cells"]
    inputs = synopsis["routed_luts"]
    luts = [cell for cell in inputs if cell["primitive"] == "LUT6"]
    if not luts:
        raise ValueError("The build has no LUT6 cells to verify")
    grid = Database(str(part.parent.parent), PART).grid()
    tile_by_site = {site: name for name in grid.tiles() for site in grid.gridinfo_at_tilename(name).sites}
    run.mkdir()
    unique = set()
    permuted = 0
    tied = 0
    assignments = run / "lut6-prediction.tsv"
    with assignments.open("x", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("cell", "frame", "word", "bit", "value"))
        for cell in luts:
            site, bel = cell["bel"].split("/")
            info = grid.gridinfo_at_tilename(tile_by_site[site])
            geometry = info.bits[BlockType.CLB_IO_CLK]
            slot = site_slot(site, bel)
            roles = model["templates"][info.tile_type][str(slot)]
            if len(roles) != ROLE_BITS:
                raise ValueError(f"Missing INIT roles at {site}/{bel}")
            sources = pin_sources(cell, synthesis[cell["cell"]])
            if sources != [("physical", value) for value in range(6)]:
                permuted += 1
            if len(set(sources)) < 6 or any(kind == "constant" for kind, _ in sources):
                tied += 1
            init = int(cell["init"], 2)
            for address, role in enumerate(roles):
                minor, word, bit, when_set = relative_coordinate(role)
                logical = sum((index if kind == "constant" else ((address >> index) & 1)) << pin
                              for pin, (kind, index) in enumerate(sources))
                value = when_set if (init >> logical) & 1 else 1 - when_set
                coord = f"{geometry.base_address + minor:08x}", geometry.offset + word, bit
                if coord in unique:
                    raise ValueError(f"Multiple LUTs claim frame position {coord}")
                unique.add(coord)
                writer.writerow((cell["cell"], *coord, value))
    report = {
        "part": PART, "scope": "All routed LUT6 cells, using their effective pins and measured physical roles",
        "build_top": synopsis["build"]["top"], "build_seed": synopsis["build"]["seed"],
        "lut6_cells": len(luts), "nonidentity_pin_maps": permuted, "constant_or_shared_inputs": tied,
        "positions": len(unique), "model_sha256": digest(args.model),
        "build_ledger_sha256": digest(build_report), "position_predictions_sha256": digest(assignments),
        "frame_decoder_part_yaml_sha256": digest(part),
    }
    (run / "prediction.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"Predicted {len(unique)} positions across {len(luts)} LUT6 cells")


def verify(args, part):
    run = args.output
    report = json.loads((run / "prediction.json").read_text())
    assignments = run / "lut6-prediction.tsv"
    if (report["model_sha256"] != digest(args.model)
            or report["build_ledger_sha256"] != digest(args.build / "build-ledger.json")
            or report["position_predictions_sha256"] != digest(assignments)
            or report["frame_decoder_part_yaml_sha256"] != digest(part)):
        raise ValueError("LUT6 prediction inputs or part geometry changed")
    targets = {("open", args.build / "design.bit")}
    if args.vivado:
        targets.add(("vivado", args.vivado))
    streams = {
        name: decode_bits(args.openxc7 / "bin/bitread", part, path) for name, path in targets
    }
    errors = []
    with assignments.open() as source:
        for row in csv.DictReader(source, delimiter="\t"):
            coord = row["frame"], int(row["word"]), int(row["bit"])
            for name, observed in streams.items():
                if (coord in observed) != (row["value"] == "1"):
                    errors.append((name, row["cell"], coord))
    if errors:
        details = ", ".join(f"{name}:{cell}:{coord}" for name, cell, coord in errors[:6])
        raise ValueError(f"{len(errors)} LUT6 positions differ from the model: {details}")
    report["verified_bitstreams_sha256"] = {name: digest(path) for name, path in sorted(targets)}
    report["result"] = "all-predicted-set-and-clear-positions-matched"
    (run / "verification.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"Verified {report['positions']} physical LUT6 positions in {len(streams)} bitstreams")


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
    if args.phase == "predict":
        predict(args, part)
    else:
        verify(args, part)


if __name__ == "__main__":
    main()
