#!/usr/bin/env python3
"""Cross-check the distributed probe's SRLC32E INIT and mode field."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from prjxray.db import Database

from compare_fasm_replay import route_counts
from verify_lut_sweep import decode_bits
import xc7target


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    part = xc7target.PART
    modules = json.loads((args.build / "routed.json").read_text())["modules"]
    srl, = (cell for module in modules.values() for cell in module["cells"].values()
            if cell["attributes"].get("X_ORIG_TYPE") == "SRLC32E")
    site, bel = srl["attributes"]["NEXTPNR_BEL"].split("/")
    init = int(srl["parameters"]["INIT"], 2)
    properties_path = args.reference / "hardblock-properties.rpt"
    properties = properties_path.read_text()
    reference_fields = {
        name: re.search(rf"^{name}\s+\S+\s+\S+\s+(\S+)", properties, re.MULTILINE)[1]
        for name in ("REF_NAME", "LOC", "BEL", "INIT")
    }
    if reference_fields != {"REF_NAME": "SRLC32E", "LOC": site, "BEL": f"SLICEM.{bel}",
                            "INIT": f"32'h{init:08X}"}:
        raise ValueError(f"The reference uses a different SRLC32E setting: {reference_fields}")

    root = xc7target.database(args.openxc7)
    grid = Database(str(root), part).grid()
    tile, = (name for name in grid.tiles() if site in grid.gridinfo_at_tilename(name).sites)
    info = grid.gridinfo_at_tilename(tile)
    mapper = grid.get_tile_segbits_at_tilename(tile)
    prefix = f"{info.tile_type}.SLICEM_X0.{bel[0]}LUT"
    coords = set()
    for feature, indexes in ((f"{prefix}.INIT", range(64)), (f"{prefix}.SRL", [0])):
        for index in indexes:
            (_, bit), = mapper.feature_to_bits(info.bits, feature, index)
            coords.add((f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32))
    if len(coords) != 65:
        raise ValueError("Expected all 64 LUT positions and one SRL mode bit")

    bitread = args.openxc7 / "bin/bitread"
    geometry = root / part / "part.yaml"
    routes = route_counts(args.reference / "route-status.rpt")
    streams = {"open": args.build / "design.bit", "vivado": args.reference / "reference.bit"}
    masks = {name: decode_bits(bitread, geometry, stream) & coords for name, stream in streams.items()}
    if masks["open"] != masks["vivado"]:
        raise ValueError("The physical SRL fields differ between the reference and open bitstreams")

    report = {
        "part": part, "status": "vivado-field-matched",
        "scope": "One SRLC32E placement and INIT setting in the distributed probe",
        "site": site, "bel": bel, "tile": tile, "init": f"{init:08x}",
        "vivado": "2026.2", "vivado_build": "6713330", "route_counts": routes,
        "matched_positions": [f"{frame}_{word:03d}_{bit:02d}" for frame, word, bit in sorted(coords)],
        "set_positions": len(masks["open"]),
        "frame_decoder_part_yaml_sha256": digest(geometry),
        "vivado_properties_sha256": digest(properties_path),
        "bitstreams_sha256": {name: digest(stream) for name, stream in streams.items()},
    }
    (args.reference / "srl-reference-comparison.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n"
    )
    print(f"Vivado and OpenXC7 agree on all {len(coords)} SRLC32E INIT and mode positions")


if __name__ == "__main__":
    main()
