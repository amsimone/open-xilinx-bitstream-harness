#!/usr/bin/env python3
"""Compare assembled DSP arithmetic modes with the measured frame assignments."""

import argparse
import json
from pathlib import Path
import sys

from prjxray.db import Database
from prjxray.grid_types import BlockType

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vivado"))

from compare_fasm_replay import position
from lut_bank import PART, digest
from slicem_wide_ram import read_stream
from verify_io_differential_slots import changes
import xc7target


def routed_modes(run):
    design = json.loads((run / "routed.json").read_text())
    module, = design["modules"].values()
    modes = {}
    for cell in module["cells"].values():
        if cell["type"] == "DSP48E1_DSP48E1":
            site = cell["attributes"]["NEXTPNR_BEL"].split("/", 1)[0]
            modes[site] = tuple(cell["parameters"].pop(name) for name in ("USE_MULT", "USE_SIMD"))
    return design, modes


def expected_fields(grid, modes, templates):
    fields = {}
    resolved = set()
    choices = {"ONE48": "single", "TWO24": "dual", "FOUR12": "quad"}
    for tile in grid.tiles():
        info = grid.gridinfo_at_tilename(tile)
        for site in info.sites.keys() & modes.keys():
            resolved.add(site)
            mult, simd = modes[site]
            if mult != "NONE" or simd not in choices:
                raise ValueError(f"Unexpected measured DSP arithmetic setting at {site}")
            half = int(site.rsplit("Y", 1)[1]) % 2
            template = templates[f"{info.tile_type}.{half}"]
            select = {name: 1 - value for name, value in template["dynamic"].items()}
            select.update(template[choices[simd]])
            window = info.bits[BlockType.CLB_IO_CLK]
            for name, value in select.items():
                minor, offset = map(int, name.split("_"))
                fields[f"{window.base_address + minor:08x}", window.offset + offset // 32, offset % 32] = value
    if resolved != modes.keys():
        raise ValueError("A routed DSP site is missing from the measured frame geometry")
    return fields


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dynamic", type=Path)
    parser.add_argument("corrected", type=Path)
    parser.add_argument("model", type=Path)
    parser.add_argument("--upstream", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    db = xc7target.database(args.openxc7)
    part = db / PART / "part.yaml"
    model = json.loads(args.model.read_text())
    if (model["part"] != PART or model["status"] != "controlled-dsp-arithmetic-extracted"
            or model["part_yaml_sha256"] != digest(part)):
        raise ValueError("Unexpected DSP arithmetic model for this part")
    baseline_routed, baseline_modes = routed_modes(args.dynamic)
    corrected_routed, modes = routed_modes(args.corrected)
    if (corrected_routed != baseline_routed or modes.keys() != baseline_modes.keys()
            or set(baseline_modes.values()) != {("DYNAMIC", "ONE48")}):
        raise ValueError("The DSP arithmetic assembly fixture changed physical layout or baseline settings")
    expected = expected_fields(Database(str(db), PART).grid(), modes, model["templates"])
    baseline = read_stream(args.openxc7, part, args.dynamic / "design.bit")
    actual = changes(baseline, read_stream(args.openxc7, part, args.corrected / "design.bit"))
    if actual != expected:
        raise ValueError("Corrected DSP assembly differs from the complete expected frame delta")
    encoder = next(args.corrected.glob("encoder.*/project.bin"))
    if digest(encoder) != digest(encoder.with_name("reference.bin")):
        raise ValueError("The Rust encoder comparison differs")
    report = {
        "part": PART, "scope": "Fixed-placement DSP arithmetic modes in the normal OpenXC7 build",
        "baseline_sha256": digest(args.dynamic / "design.bit"), "corrected_sha256": digest(args.corrected / "design.bit"),
        "project_encoder_payload_sha256": digest(encoder), "model_sha256": digest(args.model),
        "overlay_sha256": digest(args.corrected / "dsp-arithmetic-artix7/overlay.json"),
        "sites": modes, "signed_frame_changes": {position(c): v for c, v in sorted(actual.items())},
        "status": "exact-decoded-frame-delta-match",
    }
    if args.upstream:
        if routed_modes(args.upstream) != (corrected_routed, modes):
            raise ValueError("The upstream DSP assembly changed placement or setting")
        prior = changes(baseline, read_stream(args.openxc7, part, args.upstream / "design.bit"))
        report["upstream"] = {
            "sha256": digest(args.upstream / "design.bit"),
            "missing_positions": sorted(map(position, expected.keys() - prior.keys())),
            "unexplained_positions": sorted(map(position, prior.keys() - expected.keys())),
        }
    print(json.dumps(report, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
