#!/usr/bin/env python3
"""Compare a placed OpenXC7 PLL with a hashed native reference image."""

import argparse
from functools import partial
import json
from pathlib import Path
import sys

from prjxray.db import Database

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vivado"))

from compare_fasm_replay import position
from lut_bank import PART, digest
from slicem_wide_ram import read_stream
from verify_pll_settings import pll_geometry
from verify_pll_waveforms import mapped_positions
import xc7target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("model", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("case")
    parser.add_argument("--region", choices=("lower", "upper"), default="lower")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    database = xc7target.database(args.openxc7)
    part = database / PART / "part.yaml"
    model = json.loads(args.model.read_text())
    native = args.reference / f"{args.case}.bit"
    if (model["part"] != PART or model["status"] not in ("controlled-pll-settings-transferred", "controlled-pll-waveforms-predicted")
            or model[args.region]["cases"][args.case]["bitstream_sha256"] != digest(native)):
        raise ValueError("Expected the original native PLL reference")
    site = f"PLLE2_ADV_X1Y{int(args.region == 'upper')}"
    routed = args.build / "routed.json"
    module, = json.loads(routed.read_text())["modules"].values()
    pll, = (cell for cell in module["cells"].values() if cell["type"] == "PLLE2_ADV_PLLE2_ADV")
    if pll["attributes"]["NEXTPNR_BEL"] != f"{site}/PLLE2_ADV":
        raise ValueError(f"The OpenXC7 build did not place the PLL at {site}")
    grid = Database(database, PART).grid()
    tile, window = pll_geometry(grid, site)
    if tile != model[f"{args.region}_tile"]:
        raise ValueError("The open database and the native model disagree on the PLL tile")
    positions = mapped_positions(grid, tile, window)
    if len(positions) != 452:
        raise ValueError(f"The PLL position scope changed from 452 to {len(positions)}")

    open_image = args.build / "design.bit"
    read = partial(read_stream, args.openxc7, part)
    open_set, native_set = read(open_image), read(native)
    difference = sorted((open_set ^ native_set) & positions)
    if difference:
        raise ValueError(f"PLL configuration differs at {[position(key) for key in difference]}")
    for payload in args.build.glob("encoder.*/project.bin"):
        if (payload.parent / "artifacts.sha256").is_file() and digest(payload) == digest(payload.with_name("reference.bin")):
            break
    else:
        raise ValueError("Missing an exact Rust payload comparison for the PLL build")
    result = {"part": PART, "status": "absolute-pll-mapped-fields-match", "case": args.case, "site": site, "tile": tile,
              "native_settings": model[args.region]["cases"][args.case]["properties"],
              "mapped_positions_checked": len(positions), "mapped_positions_set": len(positions & open_set),
              "model_sha256": digest(args.model), "open_bitstream_sha256": digest(open_image),
              "vivado_bitstream_sha256": digest(native), "project_encoder_payload_sha256": digest(payload),
              "source_sha256": digest(args.build / "source.v"), "routed_sha256": digest(routed),
              "feature_ledger_sha256": digest(args.build / "feature-ledger.tsv")}
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
