#!/usr/bin/env python3
"""Verify a Vivado direct/bypass FF mux experiment against an open build."""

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
    build = args.build.resolve(strict=True)
    prediction_bytes = (run / "prediction.json").read_bytes()
    prediction = json.loads(prediction_bytes)
    metadata = dict(line.split("\t", 1) for line in (run / "experiment.tsv").read_text().splitlines())
    check(metadata["site"] == prediction["site"] and metadata["bel"] == "SLICEL.AFF",
          "The observed FF does not match the scoped site and BEL")
    check(metadata["local_source"] != metadata["bypass_source"], "The two data sources are identical")
    check(metadata["local_route"] == "{}" and "/CLBLL_LL_AX" in metadata["bypass_route"],
          "The requested local and AX routes were not observed")
    for variant in ("local", "bypass"):
        report = (run / f"{variant}-route.rpt").read_text()
        check("of nets with routing errors" in report and
              next(line for line in report.splitlines() if "of nets with routing errors" in line).strip().endswith("0 :"),
              f"Routing report has errors for {variant}")

    ledger_bytes = (build / "feature-ledger.tsv").read_bytes()
    check(sha256(ledger_bytes).hexdigest() == prediction["upstream_ledger_sha256"],
          "The open build uses a different feature ledger")
    part_file = args.openxc7 / f"share/prjxray-db/artix7/{metadata['part']}/part.yaml"
    bitread = args.openxc7 / "bin/bitread"
    results = {}
    for name, bitstream in (
        ("local", run / "local.bit"),
        ("bypass", run / "bypass.bit"),
        ("open", build / "design.bit"),
    ):
        enabled = decode_bits(bitread, part_file, bitstream)
        expected = prediction["bypass" if name == "bypass" else "local"]
        actual = {}
        for coordinate in expected:
            frame, word, index = coordinate.split("_")
            actual[coordinate] = int((frame, int(word), int(index)) in enabled)
        results[name] = {
            "expected": expected,
            "observed": actual,
            "matched": actual == expected,
            "bitstream_sha256": sha256(bitstream.read_bytes()).hexdigest(),
        }

    subprocess.run(["sha256sum", "--check", "--status", "inputs.sha256"], cwd=run, check=True)
    inputs = (run / "inputs.sha256").read_text().splitlines()
    record = {
        "prediction": prediction,
        "scope": "A FF input-mux field for O6 and AX at this physical site",
        "experiment": metadata,
        "driver_sha256": inputs[0].split()[0],
        "input_checkpoint_sha256": inputs[1].split()[0],
        "prediction_sha256": sha256(prediction_bytes).hexdigest(),
        "frame_decoder_part_yaml_sha256": sha256(part_file.read_bytes()).hexdigest(),
        "vivado_elapsed_seconds": vivado_elapsed_seconds(run / "vivado.log"),
        "results": results,
    }
    (run / "verification.json").write_text(json.dumps(record, indent=2) + "\n")
    check(all(result["matched"] for result in results.values()),
          "FF mux comparison failed. See verification.json")
    print("Vivado O6 and AX controls matched. All four coordinates also matched the open bitstream's O6 selection.")


if __name__ == "__main__":
    main()
