#!/usr/bin/env python3
"""Check the open DSP pipeline bits against independent Vivado mutations."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from compare_fasm_replay import coordinate, route_counts
from verify_lut_sweep import decode_bits
import xc7target


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("open_bitstream", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    prediction_file = args.run / "prediction.json"
    prediction = json.loads(prediction_file.read_text())
    if (prediction["checkpoint_sha256"] != digest(args.checkpoint)
            or prediction["open_bitstream_sha256"] != digest(args.open_bitstream)
            or prediction["driver_sha256"] != digest(Path(__file__).with_name("dsp_register_sweep.tcl"))):
        raise ValueError("Prediction checkpoint, open bitstream or driver changed")
    part = xc7target.database(args.openxc7) / prediction["part"] / "part.yaml"
    bitread = args.openxc7 / "bin/bitread"
    routes = route_counts(args.run / "route-status.rpt")
    targets = {name: coordinate(value) for name, value in prediction["coordinates"].items()}
    results = {}
    data = {}
    for case, expected in prediction["cases"].items():
        path = args.open_bitstream if case == "open" else args.run / f"{case}.bit"
        bits = decode_bits(bitread, part, path)
        observed = {name: int(coord in bits) for name, coord in targets.items()}
        if expected != observed:
            raise ValueError(f"Unexpected DSP pipeline bits in {case}: {observed} vs {expected}")
        results[case] = {"bitstream_sha256": digest(path), "observed": observed, "matched": True}
        if case != "open":
            data[case] = bits
    other = set().union(*(bits ^ data["m0_p0"] for bits in data.values())) - set(targets.values())
    report = {
        "scope": "MREG and PREG configuration at the nominated DSP48E1 site",
        "experiment": {"part": prediction["part"], "site": prediction["site"],
                       "vivado": "2026.2", "vivado_build": "6713330",
                       "route_counts": routes},
        "prediction": prediction,
        "prediction_sha256": digest(prediction_file),
        "frame_decoder_part_yaml_sha256": digest(part),
        "results": results,
        "additional_changed_positions": sorted(f"{frame}_{word:03d}_{bit:02d}" for frame, word, bit in other),
    }
    (args.run / "verification.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"Matched the two DSP register bits in {len(results)} cases. Additional Vivado changes: {len(other)}")


if __name__ == "__main__":
    main()
