#!/usr/bin/env python3
"""Compare differential output assembly with a measured Basys 3 mixture."""

import argparse
import json
from pathlib import Path
import sys

from prjxray.db import Database
from prjxray.grid_types import BlockType

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vivado"))

from compare_fasm_replay import coordinate, position
from lut_bank import PART, digest
from slicem_wide_ram import read_stream
from verify_io_differential_slots import relative_fields, to_relative, changes
from verify_pseudo_differential_encoding import BASELINE as PSEUDO_BASELINE, OUTPUT_FRAMES, output_fields
import xc7target


def routed_without_standards(run, pins, modes):
    routed = json.loads((run / "routed.json").read_text())
    module, = routed["modules"].values()
    pads = {cell["attributes"]["PACKAGE_PIN"]: cell["attributes"] for cell in module["cells"].values()
            if cell["type"] == "PAD" and "PACKAGE_PIN" in cell["attributes"]}
    for pair, mode in zip(pins, modes):
        for pin in pair:
            pad = pads[pin]
            if pad["X_IO_DIR"] != "OUT" or pad.pop("IOSTANDARD") != mode:
                raise ValueError(f"The routed pad at {pin} does not match the fixture")
    return routed


def encoded_payload(run):
    for path in sorted(run.glob("encoder.*/project.bin")):
        reference = path.with_name("reference.bin")
        if reference.is_file() and digest(path) == digest(reference):
            return digest(path)
    raise ValueError(f"Missing an exact Rust encoder comparison in {run}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("corrected", type=Path)
    parser.add_argument("definition", type=Path)
    parser.add_argument("case")
    parser.add_argument("--upstream", type=Path)
    profiles = parser.add_mutually_exclusive_group()
    profiles.add_argument("--encoding", type=Path)
    profiles.add_argument("--true-baseline", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    model = json.loads(args.definition.read_text())
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    status = "controlled-io-pseudo-differential-verified" if args.encoding else "controlled-io-differential-slots-verified"
    if (model["part"] != PART or model["status"] != status
            or model["part_yaml_sha256"] != digest(part)):
        raise ValueError("Expected a verified Basys 3 differential output definition")
    case = model["cases"][args.case]
    pins = model["pins_by_pair"]
    modes = case["modes"]
    baseline_modes = [PSEUDO_BASELINE if args.encoding else "LVDS_25"] * len(pins)
    placement = routed_without_standards(args.baseline, pins, baseline_modes)
    if routed_without_standards(args.corrected, pins, modes) != placement:
        raise ValueError("The open differential output fixture changed placement or routing")
    base = read_stream(args.openxc7, part, args.baseline / "design.bit")
    corrected = read_stream(args.openxc7, part, args.corrected / "design.bit")
    actual = changes(base, corrected)
    expected = {coordinate(name): value for name, value in case["predicted"].items()}
    if actual != expected:
        raise ValueError("The complete open frame delta differs from the verified differential output case")
    report = {
        "part": PART, "case": args.case, "modes": modes,
        "baseline_sha256": digest(args.baseline / "design.bit"),
        "corrected_sha256": digest(args.corrected / "design.bit"),
        "definition_sha256": digest(args.definition), "reference_sha256": case["bitstream_sha256"],
        "corrected_feature_ledger_sha256": digest(args.corrected / "feature-ledger.tsv"),
        "overlay_sha256": digest(args.corrected / "differential-artix7/overlay.json"),
        "project_encoder_payload_sha256": encoded_payload(args.corrected),
        "decoded_frame_delta_matches": len(expected), "status": "exact-decoded-frame-delta-match",
    }
    if args.encoding:
        profile = json.loads(args.encoding.read_text())
        if (profile["status"] != "controlled-io-pseudo-differential-output-encoding-verified"
                or profile["source_models_sha256"].get(args.definition.name) != digest(args.definition)):
            raise ValueError("The absolute IOB output encoding uses different source evidence")
        grid = Database(str(part.parent.parent), PART).grid()
        for image, standards in ((base, baseline_modes), (corrected, modes)):
            for tile, mode in zip(model["tiles_by_pair"], standards):
                window = grid.gridinfo_at_tilename(tile).bits[BlockType.CLB_IO_CLK]
                actual_fields = to_relative(dict.fromkeys(output_fields(image, window), 1))
                if actual_fields.keys() != set(profile["relative_set_fields"][mode]):
                    raise ValueError(f"The absolute open IOB output fields differ at {tile}")
        report["absolute_encoding_sha256"] = digest(args.encoding)
        report["absolute_iob_tiles_checked_per_build"] = len(pins)
        if args.upstream:
            raise ValueError("The previous pseudo-differential build needs its own baseline")
    if args.true_baseline:
        profile = json.loads(args.true_baseline.read_text())
        if (profile["status"] != "controlled-io-true-differential-baseline-verified"
                or profile["source_models_sha256"].get(args.definition.name) != digest(args.definition)):
            raise ValueError("The absolute true differential baseline uses different source evidence")
        grid = Database(str(part.parent.parent), PART).grid()
        initial = set(profile["baseline_set_fields"])
        for tile in model["tiles_by_pair"]:
            window = grid.gridinfo_at_tilename(tile).bits[BlockType.CLB_IO_CLK]
            base_fields = to_relative(dict.fromkeys(output_fields(base, window), 1))
            corrected_fields = to_relative(dict.fromkeys(output_fields(corrected, window), 1))
            changed = {coord: value for coord, value in relative_fields(expected, window).items()
                       if coord[0] in OUTPUT_FRAMES}
            if base_fields.keys() != initial or corrected_fields.keys() != initial ^ to_relative(changed).keys():
                raise ValueError(f"The absolute true differential output fields differ at {tile}")
        report["absolute_baseline_sha256"] = digest(args.true_baseline)
        report["absolute_iob_tiles_checked_per_build"] = len(pins)
    if args.upstream:
        if routed_without_standards(args.upstream, pins, modes) != placement:
            raise ValueError("The upstream comparison changed placement or routing")
        previous = changes(base, read_stream(args.openxc7, part, args.upstream / "design.bit"))
        report["upstream"] = {
            "bitstream_sha256": digest(args.upstream / "design.bit"),
            "missing_changes": sorted(map(position, expected.keys() - previous.keys())),
            "unexpected_changes": sorted(map(position, previous.keys() - expected.keys())),
            "wrong_polarities": sorted(position(coord) for coord in expected.keys() & previous.keys()
                                       if expected[coord] != previous[coord]),
        }
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
