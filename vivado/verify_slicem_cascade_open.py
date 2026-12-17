#!/usr/bin/env python3
"""Check SRL cascade fields in an open build and its matched Vivado reference."""

import argparse
import csv
import json
from pathlib import Path
import re

from prjxray.db import Database

from compare_fasm_replay import position, route_counts
from lut_bank import PART, digest
from slicem_cascade import INPUTS, LAYERS, mux_positions
from slicem_storage_bank import lut_positions, mode_positions, predicted_changes
from slicem_wide_ram import TOOL, check_files, checked_bits, json_text, read_stream, write_files
import xc7target


def physical_predictions(build, db, lut, storage):
    grid = db.grid()
    site_tiles = {site: tile for tile in grid.tiles()
                  for site, kind in grid.gridinfo_at_tilename(tile).sites.items() if kind == "SLICEM"}
    synthesized = json.loads((build / "synthesized.json").read_text())["modules"]["slicem_srl_cascade"]
    initial = {}
    for name, cell in synthesized["cells"].items():
        if cell["type"] != "SRLC32E":
            continue
        if cell["connections"]["A"] != synthesized["netnames"]["address"]["bits"]:
            raise ValueError(f"The synthesized address bus differs for {name}")
        initial[name] = int(cell["parameters"]["INIT"], 2)
    routed = json.loads((build / "routed.json").read_text())["modules"]["top"]
    address = [routed["netnames"][f"address[{bit}]"]["bits"] for bit in range(5)]
    cells, driven, inputs = {}, {}, {}
    for name, cell in routed["cells"].items():
        attrs = cell["attributes"]
        if attrs.get("X_ORIG_TYPE") != "SRLC32E":
            continue
        site, bel = attrs["NEXTPNR_BEL"].split("/")
        if int(cell["parameters"]["INIT"], 2) != initial[name]:
            raise ValueError(f"The open SRL INIT changed for {name}")
        if [cell["connections"][f"A{pin}"] for pin in range(2, 7)] != address:
            raise ValueError(f"The open SRL address mapping does not match calibration for {name}")
        cells[name] = (site, site_tiles[site], "srl32", bel)
        (inputs[name],) = cell["connections"]["DI1"]
        for edge in cell["connections"]["MC31"]:
            if edge in driven:
                raise ValueError(f"Duplicate cascade source for net {edge}")
            driven[edge] = site, bel[0]
    if len(cells) != 16 or cells.keys() != initial.keys():
        raise ValueError("The fixture must preserve all sixteen SRLC32E primitives")
    expected = mode_positions(db, cells)
    geometry = lut_positions(db, lut, cells)
    for coords in geometry.values():
        expected.update(dict.fromkeys(coords, 0))
    for name, changes in predicted_changes(cells, initial, storage["templates"]).items():
        for index, value in changes:
            expected[geometry[name][index]] = value
    paths = set()
    for name, (site, tile, _, bel) in cells.items():
        letter = bel[0]
        source = driven.get(inputs[name])
        if source is not None and (letter == "D" or source != (site, LAYERS[LAYERS.index(letter) - 1])):
            raise ValueError(f"The cascade input for {name} is outside its dedicated site path")
        if letter in INPUTS:
            fabric = source is None
            expected[mux_positions(grid, tile)[letter]] = int(fabric)
            paths.add(f"{site}/{letter}DI1MUX:{INPUTS[letter][int(fabric)]}")
    if not paths or len(expected) != 67 * len(cells) + len(paths):
        raise ValueError("Missing or overlapping physical SRL configuration fields")
    source = (build / "source.v").read_text()
    for name, (site, _, _, bel) in cells.items():
        pattern = rf"""\(\* DONT_TOUCH = "TRUE" \*\)(\s+SRLC32E #\(.INIT\(32'h[0-9A-Fa-f]+\)\) {re.escape(name)} )"""
        attribute = f'(* LOC = "{site}", BEL = "{bel}", DONT_TOUCH = "TRUE" *)'
        source, count = re.subn(pattern, lambda match: attribute + match[1], source)
        if count != 1:
            raise ValueError(f"Could not bind the reference location for {name}")
    files = {
        "cascade.v": source, "sites.txt": "".join(f"{site}\n" for site in sorted({row[0] for row in cells.values()})),
        "positions.json": json_text({position(coord): value for coord, value in expected.items()}),
    }
    return cells, paths, expected, files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "verify"))
    parser.add_argument("build", type=Path)
    parser.add_argument("lut_model", type=Path)
    parser.add_argument("storage_model", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    db = Database(str(part.parent.parent), PART)
    lut, storage = (json.loads(path.read_text()) for path in (args.lut_model, args.storage_model))
    if (lut["status"] != "lut-init-bank-extracted" or storage["status"] != "controlled-slicem-storage-extracted"
            or lut["part"] != PART or storage["part"] != PART):
        raise ValueError("Expected the verified LUT6 and SRLC32E geometry")
    cells, paths, expected, files = physical_predictions(args.build, db, lut, storage)
    if args.phase == "prepare":
        write_files(args.run, files)
        print(f"Prepared {len(expected)} SRL configuration predictions at the open placement")
        return
    check_files(args.run, files)
    placed = {name: (site, f"SLICEM.{bel}") for name, (site, _, _, bel) in cells.items()}
    with (args.run / "actual.tsv").open() as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    actual = {row["cell"]: (row["site"], row["bel"]) for row in rows}
    if len(rows) != len(placed) or actual != placed:
        raise ValueError("The placed Vivado SRL fixture differs from the open placement")
    observed_paths = set((args.run / "site-pips.txt").read_text().splitlines())
    if observed_paths != paths:
        raise ValueError(f"The Vivado DI1MUX paths differ: {', '.join(sorted(paths ^ observed_paths))}")
    streams = {"open": args.build / "design.bit", "vivado": args.run / "reference.bit"}
    for kind, raw in streams.items():
        checked_bits(read_stream(args.openxc7, part, raw), expected, kind)
    result = {
        **TOOL, "status": "vivado-field-matched",
        "scope": "SRLC32E mode, INIT, and DI1MUX positions at matched open and Vivado placements",
        "matched_positions": sorted(map(position, expected)),
        "bitstreams_sha256": {kind: digest(path) for kind, path in streams.items()},
        "route_counts": route_counts(args.run / "route-status.rpt"),
        "open_routed_sha256": digest(args.build / "routed.json"),
        "evidence_sha256": {name: digest(args.run / name)
                            for name in (*files, "reference.dcp", "actual.tsv", "site-pips.txt")},
    }
    (args.run / "field-comparison.json").write_text(json_text(result))
    print(f"OpenXC7 and Vivado matched all {len(expected)} cascade mode, INIT, and input mux positions")


if __name__ == "__main__":
    main()
