#!/usr/bin/env python3
"""Predict every untested LUT2 INIT and independently check it in Vivado."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
from struct import iter_unpack, pack_into
import subprocess
from tempfile import TemporaryDirectory, mkdtemp

from verify_lut_sweep import FLIPS, check, vivado_elapsed_seconds


def read_inputs(sweep, mapping):
    baseline = (sweep / "baseline/lut_probe.bin").read_bytes()
    evidence = mapping["experiment"]
    check(sha256(baseline).hexdigest() == evidence["raw_sha256"]["baseline"],
          "Baseline bitstream differs from the accepted mapping")
    baseline_init = int(evidence["init_values"]["baseline"].split("'h")[1], 16)
    tested = sorted(int(init.split("'h")[1], 16) for init in evidence["init_values"].values())
    check(len(tested) == 6 and len(set(tested)) == 6, "Expected the six original LUT2 settings")

    resolved_masks = []
    for index, (name, entry) in enumerate(zip(FLIPS, mapping["entries"], strict=True)):
        bitstream = (sweep / name / "lut_probe.bin").read_bytes()
        check(sha256(bitstream).hexdigest() == evidence["raw_sha256"][name],
              f"{name} differs from the accepted mapping")
        check(entry["init_bit"] == index, f"Expected mapping for INIT bit {index}")
        differences = {}
        for word, ((before,), (after,)) in enumerate(
            zip(iter_unpack(">I", baseline), iter_unpack(">I", bitstream), strict=True)
        ):
            if before != after:
                differences[word] = before ^ after
        expected = Counter(int(item["mask"], 16) for item in entry["words"])
        check(Counter(differences.values()) == expected,
              f"Raw words in {name} do not agree with the accepted frame masks")
        resolved_masks.append(differences)
    return baseline, baseline_init, tested, resolved_masks


def write_predictions(run, sweep, mapping_path, driver):
    mapping_bytes = mapping_path.read_bytes()
    mapping = json.loads(mapping_bytes)
    check(mapping["status"] == "transfer-verified" and mapping["feature"] == "LUT2.INIT",
          "Expected the transfer-verified LUT2 mapping")
    checkpoint = sweep / "relocated.dcp"
    checkpoint_hash = sha256(checkpoint.read_bytes()).hexdigest()
    check(checkpoint_hash == mapping["experiment"]["relocated_checkpoint_sha256"],
          "Routed checkpoint differs from the accepted mapping")
    baseline, baseline_init, tested, masks = read_inputs(sweep, mapping)
    values = sorted(set(range(16)) - set(tested))

    expected = {}
    for init in values:
        output = bytearray(baseline)
        delta = baseline_init ^ init
        for index, mask in enumerate(masks):
            if delta & (1 << index):
                for word, bits in mask.items():
                    offset = word * 4
                    value = int.from_bytes(output[offset:offset + 4], "big")
                    pack_into(">I", output, offset, value ^ bits)
        expected[f"{init:X}"] = sha256(output).hexdigest()
        destination = run / "predicted" / f"init-{init:X}.bin"
        destination.write_bytes(output)

    prediction = {
        "part": mapping["part"],
        "site": mapping["site"],
        "bel": mapping["bel"],
        "input_pin_map": mapping["input_pin_map"],
        "vivado": mapping["vivado"],
        "mapping_sha256": sha256(mapping_bytes).hexdigest(),
        "routed_checkpoint_sha256": checkpoint_hash,
        "driver_sha256": sha256(driver.read_bytes()).hexdigest(),
        "existing_init_values": [f"{value:X}" for value in tested],
        "predicted_raw_sha256": expected,
    }
    path = run / "prediction.json"
    path.write_text(json.dumps(prediction, indent=2) + "\n")
    print(f"Recorded predictions for INIT {', '.join(expected)} before running Vivado.", flush=True)
    return checkpoint, prediction


def check_results(run, prediction, codec):
    manifest = (run / "experiment.tsv").read_bytes()
    recorded = dict(line.split("\t", 1) for line in manifest.decode().splitlines())
    for name in ("part", "site"):
        check(recorded[name] == prediction[name], f"Vivado reported a different {name}")
    check(recorded["input_pin_map"].split() == sorted(prediction["input_pin_map"]),
          "Vivado reported a different physical pin map")
    check(recorded["vivado"] == prediction["vivado"]["version"] and
          int(recorded["vivado_build"]) == prediction["vivado"]["build"],
          "Vivado reported a different version or build")

    observed = {}
    mismatches = {}
    with TemporaryDirectory(prefix="xc7-lut-matrix-") as directory:
        workspace = Path(directory)
        for init, expected_hash in prediction["predicted_raw_sha256"].items():
            check(recorded[f"init-{init}"].upper() == f"4'H{init}",
                  f"Vivado recorded the wrong INIT value for {init}")
            predicted = (run / "predicted" / f"init-{init}.bin").read_bytes()
            check(sha256(predicted).hexdigest() == expected_hash,
                  f"Prediction for INIT {init} changed after generation")
            fixture = run / f"init-{init}" / "lut_probe.bit"
            actual = fixture.with_suffix(".bin").read_bytes()
            expected_outputs = (("payload", actual), ("roundtrip", fixture.read_bytes()))
            for operation, expected in expected_outputs:
                output = workspace / f"{operation}-{init}"
                subprocess.run([codec, operation, fixture, output], check=True)
                check(output.read_bytes() == expected, f"{operation} failed for INIT {init}")
            observed[init] = sha256(actual).hexdigest()
            if actual != predicted:
                mismatches[init] = {
                    "expected_bytes": len(predicted),
                    "observed_bytes": len(actual),
                    "differing_bits_in_shared_bytes": sum(
                        (before ^ after).bit_count() for before, after in zip(predicted, actual)
                    ),
                }
    report = {
        **prediction,
        "prediction_sha256": sha256((run / "prediction.json").read_bytes()).hexdigest(),
        "vivado_manifest_sha256": sha256(manifest).hexdigest(),
        "observed_raw_sha256": observed,
        "mismatches": mismatches,
        "new_byte_exact_matches": len(observed) - len(mismatches),
        "new_comparisons": len(observed),
        "verified_legal_init_values": len(prediction["existing_init_values"]) + len(observed) - len(mismatches),
        "legal_init_values": 16,
        "vivado_elapsed_seconds": vivado_elapsed_seconds(run / "vivado.log"),
    }
    (run / "verification.json").write_text(json.dumps(report, indent=2) + "\n")
    check(not mismatches, f"Prediction mismatches for INIT {', '.join(mismatches)}. See verification.json")
    print(f"All {len(observed)} new Vivado raw bitstreams match. Verified all 16 legal INIT values.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sweep", type=Path)
    parser.add_argument("mapping", type=Path)
    parser.add_argument("codec", type=Path)
    args = parser.parse_args()
    project = Path(__file__).resolve().parent.parent
    run_root = project / "runs"
    run_root.mkdir(exist_ok=True)
    run = Path(mkdtemp(prefix="lut-init-matrix.", dir=run_root))
    (run / "predicted").mkdir()
    print(f"Writing INIT matrix artifacts to {run}", flush=True)
    driver = project / "vivado/lut_init_matrix.tcl"
    checkpoint, prediction = write_predictions(
        run, args.sweep.resolve(strict=True), args.mapping.resolve(strict=True), driver
    )
    codec = args.codec.resolve(strict=True)
    vivado = os.environ.get("VIVADO_BIN", str(Path.home() / "2026.2/Vivado/bin/vivado"))
    try:
        with (run / "console.log").open("w") as log:
            subprocess.run(
                [vivado, "-mode", "batch", "-source", driver, "-tclargs", checkpoint,
                 prediction["part"], prediction["site"], " ".join(prediction["input_pin_map"]),
                 " ".join(prediction["predicted_raw_sha256"])],
                cwd=run, stdout=log, stderr=subprocess.STDOUT, check=True,
            )
    except subprocess.CalledProcessError as error:
        raise SystemExit(f"Vivado failed with exit code {error.returncode}. See {run / 'console.log'}")
    check_results(run, prediction, codec)


if __name__ == "__main__":
    main()
