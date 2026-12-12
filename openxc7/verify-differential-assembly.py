#!/usr/bin/env python3
"""Compare differential output assembly with a measured Basys 3 mixture."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vivado"))

from compare_fasm_replay import coordinate, position
from lut_bank import PART, digest
from slicem_wide_ram import read_stream
from verify_io_differential_slots import changes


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
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    model = json.loads(args.definition.read_text())
    part = args.openxc7 / "share/prjxray-db/artix7" / PART / "part.yaml"
    if (model["part"] != PART or model["status"] != "controlled-io-differential-slots-verified"
            or model["part_yaml_sha256"] != digest(part)):
        raise ValueError("Expected a verified Basys 3 differential output definition")
    case = model["cases"][args.case]
    pins = model["pins_by_pair"]
    modes = case["modes"]
    placement = routed_without_standards(args.baseline, pins, ["LVDS_25"] * len(pins))
    if routed_without_standards(args.corrected, pins, modes) != placement:
        raise ValueError("The open differential output fixture changed placement or routing")
    base = read_stream(args.openxc7, part, args.baseline / "design.bit")
    actual = changes(base, read_stream(args.openxc7, part, args.corrected / "design.bit"))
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
