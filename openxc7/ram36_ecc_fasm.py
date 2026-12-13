#!/usr/bin/env python3
"""Emit the named Project X-Ray ECC features omitted by nextpnr-xilinx."""

import argparse
import json
from pathlib import Path

import fasm
from prjxray.db import Database


ECC_FIELDS = ("EN_ECC_READ", "EN_ECC_WRITE")
ECC_WIDTH_FIELD = dict(zip(ECC_FIELDS, ("READ_WIDTH_A", "WRITE_WIDTH_B")))
ADDED_FASM = "ram36-ecc.fasm"


def routed_ecc_features(run, database):
    routed = json.loads((run / "routed.json").read_text())
    grid = database.grid()
    features = set()
    tiles = {site: tile for tile in grid.tiles()
             for site, kind in grid.gridinfo_at_tilename(tile).sites.items() if kind == "RAMBFIFO36E1"}
    for module in routed["modules"].values():
        for cell in module["cells"].values():
            if cell["type"] != "RAMB36E1_RAMB36E1":
                continue
            parameters = cell["parameters"]
            enabled = [field for field in ECC_FIELDS if parameters.get(field) == "TRUE"]
            if not enabled:
                continue
            site, bel = cell["attributes"]["NEXTPNR_BEL"].split("/", 1)
            if bel != "RAMB36E1":
                raise ValueError(f"Unexpected RAMB36 ECC placement at {site}/{bel}")
            if parameters.get("RAM_MODE") != "SDP" or any(
                int(parameters[ECC_WIDTH_FIELD[field]], 2) != 72 for field in enabled
            ):
                raise ValueError(f"RAMB36 ECC at {site} requires a 72-bit simple-dual-port ECC port")
            features.update(f"{tiles[site]}.RAMB36.{field}" for field in enabled)
    return features


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("database", type=Path)
    parser.add_argument("part")
    args = parser.parse_args()
    path = args.run / "design.fasm"
    existing = {feature.feature for line in fasm.parse_fasm_filename(str(path)) if line.set_feature
                for feature in fasm.canonical_features(line.set_feature)}
    wanted = routed_ecc_features(args.run, Database(str(args.database), args.part))
    additions = sorted(wanted - existing)
    if additions:
        fragment = "\n".join(additions) + "\n"
        with (args.run / ADDED_FASM).open("x") as output:
            output.write(fragment)
        with path.open("a") as output:
            output.write("\n" + fragment)


if __name__ == "__main__":
    main()
