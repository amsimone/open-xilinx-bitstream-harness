#!/usr/bin/env python3
"""Match a wide RAM open build against a Vivado reference at its routed sites."""

import argparse
import json
from pathlib import Path
import re

from prjxray.db import Database

from compare_fasm_replay import position, route_counts
from lut_bank import PART, digest
from slicem_storage_bank import lut_positions, mode_positions
from slicem_wide_ram import WIDTHS, check_files, checked_bits, controls, json_text, read_stream, write_files
import xc7target


def predictions(build, db, lut):
    grid = db.grid()
    tile_for_site = {site: tile for tile in grid.tiles()
                     for site, kind in grid.gridinfo_at_tilename(tile).sites.items() if kind == "SLICEM"}
    module = "slicem_wide_ram"
    synthesized = json.loads((build / "synthesized.json").read_text())["modules"][module]["cells"]
    widths = {f"RAM{width}X1S": width for width in WIDTHS}
    sources = {name: cell for name, cell in synthesized.items() if cell["type"] in widths}
    if sorted(widths[cell["type"]] for cell in sources.values()) != sorted(WIDTHS * 2):
        raise ValueError("Expected two source macros for each RAM width")
    routed = json.loads((build / "routed.json").read_text())["modules"]["top"]["cells"]
    placement = {}
    words = {}
    sites = {}
    indices = {name: set() for name in sources}
    for name, cell in routed.items():
        attributes = cell["attributes"]
        if attributes.get("X_ORIG_TYPE") != "RAMD64E":
            continue
        parent, leaf = name.split("/", 1)
        original = sources[parent]
        width = widths[original["type"]]
        index = 0 if leaf == "SP" and width == 64 else int(leaf.removeprefix("ADDR"))
        site, bel = attributes["NEXTPNR_BEL"].split("/")
        if (not 0 <= index < width // 64 or index in indices[parent] or bel != f"{'DCBA'[index]}6LUT"
                or sites.setdefault(parent, site) != site):
            raise ValueError(f"Unexpected packed RAM footprint for {name}")
        if any(attributes.get(f"X_ORIG_PORT_A{k + 1}") != f"RADR{k}" for k in range(6)):
            raise ValueError(f"Unexpected open RAM address pin order for {name}")
        value = int(original["parameters"]["INIT"], 2) >> (64 * index) & ((1 << 64) - 1)
        if int(cell["parameters"]["INIT"], 2) != value:
            raise ValueError(f"The packed RAM INIT differs for {name}")
        placement[name] = site, tile_for_site[site], "ram64", bel
        words[name] = value
        indices[parent].add(index)
    if (len(set(sites.values())) != len(sources)
            or any(len(indices[name]) != widths[cell["type"]] // 64 for name, cell in sources.items())):
        raise ValueError("Each wide RAM macro must occupy its own complete slice footprint")
    expected = mode_positions(db, placement)
    for name, coords in lut_positions(db, lut, placement).items():
        expected.update({coord: words[name] >> bit & 1 for bit, coord in enumerate(coords)})
    for name, site in sites.items():
        expected.update({coord: int(widths[sources[name]["type"]] >= width)
                         for coord, width in controls(grid, tile_for_site[site])})
    if len(expected) != len(placement) * 67 + 2 * len(sites):
        raise ValueError("Physical RAM positions overlap")

    constraints = {cell["attributes"]["LOC"]: (f'LOC = "{sites[name]}", BEL = "D6LUT"'
                   if widths[cell["type"]] == 64 else f'LOC = "{sites[name]}"')
                   for name, cell in sources.items()}
    source, substitutions = re.subn(r'LOC = "(SLICE_X\d+Y\d+)"', lambda match: constraints[match[1]],
                                    (build / "source.v").read_text())
    if len(constraints) != len(sources) or substitutions != len(constraints):
        raise ValueError("The fixture has an unexpected set of source placements")
    return expected, {
        "source.v": source, "positions.json": json_text({position(coord): value for coord, value in expected.items()}),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "verify"))
    parser.add_argument("build", type=Path)
    parser.add_argument("lut_model", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    db = Database(str(part.parent.parent), PART)
    lut = json.loads(args.lut_model.read_text())
    if lut["part"] != PART or lut["status"] != "lut-init-bank-extracted":
        raise ValueError("Expected the verified LUT6 geometry")
    expected, files = predictions(args.build, db, lut)
    if args.phase == "prepare":
        write_files(args.run, files)
        print(f"Prepared {len(expected)} wide RAM position predictions at the open placement")
        return
    check_files(args.run, files)
    streams = {"open": args.build / "design.bit", "vivado": args.run / "reference.bit"}
    for kind, stream in streams.items():
        checked_bits(read_stream(args.openxc7, part, stream), expected, kind)
    result = {
        "part": PART, "status": "vivado-field-matched", "vivado": "2026.2", "vivado_build": "6713330",
        "scope": "Write-address controls, RAM modes, and INIT fields for RAM64X1S, RAM128X1S, and RAM256X1S",
        "matched_positions": sorted(map(position, expected)),
        "bitstreams_sha256": {kind: digest(stream) for kind, stream in streams.items()},
        "source_sha256": digest(args.run / "source.v"), "prediction_sha256": digest(args.run / "positions.json"),
        "open_routed_sha256": digest(args.build / "routed.json"),
        "reference_checkpoint_sha256": digest(args.run / "reference.dcp"),
        "route_counts": route_counts(args.run / "route-status.rpt"),
    }
    (args.run / "field-comparison.json").write_text(json_text(result))
    print(f"OpenXC7 and Vivado matched all {len(expected)} wide RAM positions")


if __name__ == "__main__":
    main()
