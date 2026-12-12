#!/usr/bin/env python3
"""Verify both states of the scoped AFF initialization, reset and clock fields."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from verify_lut_sweep import check, decode_bits, vivado_elapsed_seconds


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("build", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    run = args.run.resolve(strict=True)
    data = (run / "prediction.json").read_bytes()
    prediction = json.loads(data)
    metadata = dict(line.split("\t", 1) for line in (run / "experiment.tsv").read_text().splitlines())
    check(metadata["site"] == "SLICE_X0Y2" and metadata["bel"] == "SLICEL.AFF",
          "Expected the capture FF at SLICE_X0Y2/AFF")
    subprocess.run(["sha256sum", "--check", "--status", "inputs.sha256"], cwd=run, check=True)
    manifest = (run / "inputs.sha256").read_text().splitlines()

    bitread = args.openxc7 / "bin/bitread"
    part = args.openxc7 / f"share/prjxray-db/artix7/{metadata['part']}/part.yaml"
    coordinates = {}
    for name, coord in prediction["coordinates"].items():
        frame, word, bit = coord.split("_")
        coordinates[name] = (frame, int(word), int(bit))
    targets = {name: run / f"{name}.bit" for name in prediction["cases"]}
    targets["open"] = args.build / "design.bit"
    results = {}
    for name, bitstream in targets.items():
        if name != "open":
            route = (run / f"{name}-route.rpt").read_text()
            status = next(line for line in route.splitlines() if "of nets with routing errors" in line)
            check(status.strip().endswith("0 :"), f"Routing errors in {name}")
        bits = decode_bits(bitread, part, bitstream)
        expected = prediction["cases"]["baseline" if name == "open" else name]
        observed = {key: int(coord in bits) for key, coord in coordinates.items()}
        results[name] = {"expected": expected, "observed": observed, "matched": observed == expected,
                         "bitstream_sha256": sha256(bitstream.read_bytes()).hexdigest()}

    report = {
        "scope": "Capture AFF at this site, independently controlled initialization, reset and clock settings",
        "experiment": metadata,
        "prediction": prediction,
        "prediction_sha256": sha256(data).hexdigest(),
        "driver_sha256": manifest[0].split()[0],
        "checkpoint_sha256": manifest[1].split()[0],
        "vivado_elapsed_seconds": vivado_elapsed_seconds(run / "vivado.log"),
        "results": results,
    }
    (run / "verification.json").write_text(json.dumps(report, indent=2) + "\n")
    check(all(result["matched"] for result in results.values()),
          "Some capture FF modes differ from prediction. See verification.json")
    print("All four capture FF fields matched in their positive and negative controls and in the open build.")


if __name__ == "__main__":
    main()
