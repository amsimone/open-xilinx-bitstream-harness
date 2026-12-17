#!/usr/bin/env python3
"""Check one LUT instance in an open build against a controlled Vivado sweep."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import xc7target


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def frame_bits(bitread, part_file, bitstream):
    output = subprocess.check_output(
        [bitread, "-y", "-part_file", part_file, bitstream], text=True
    )
    bits = set()
    for line in output.splitlines():
        if re.fullmatch(r"bit_[0-9a-f]{8}_[0-9]{3}_[0-9]{2}", line):
            _, frame, word, bit = line.split("_")
            bits.add((frame, int(word), int(bit)))
    require(bits, f"No configuration bits decoded from {bitstream}")
    return bits


def expand(entry):
    return {
        (row["frame"][2:], row["word"], bit)
        for row in entry["words"] for bit in range(32)
        if int(row["mask"], 16) & (1 << bit)
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("mapping", type=Path)
    parser.add_argument("prediction", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()

    ledger_path = args.build / "build-ledger.json"
    ledger = json.loads(ledger_path.read_text())
    mapping_bytes = args.mapping.read_bytes()
    mapping = json.loads(mapping_bytes)
    prediction_bytes = args.prediction.read_bytes()
    prediction = json.loads(prediction_bytes)
    require(mapping["part"] == ledger["build"]["part"], "The sweep used a different part")
    require(mapping["site"] == prediction["site"] and mapping["bel"] == prediction["bel"] and
            mapping["input_pin_map"] == prediction["input_pin_map"],
            "The sweep did not test the predicted BEL and physical input pins")
    for name in ("fasm", "routed_design"):
        filename = "design.fasm" if name == "fasm" else "routed.json"
        require(sha256((args.build / filename).read_bytes()).hexdigest() == prediction[f"{name}_sha256"],
                f"{filename} differs from the build used for prediction")

    absolute_bel = f"{mapping['site']}/{mapping['bel'].split('.')[-1]}"
    cells = [cell for cell in ledger["routed_luts"] if cell["bel"] == absolute_bel]
    require(len(cells) == 1 and cells[0]["primitive"] == "LUT2", "Expected one routed LUT2 at the tested BEL")
    cell = cells[0]
    pins = sorted(f"{logical}:{physical}" for logical, physical in cell["physical_input_pins"].items())
    init = int(cell["init"], 2)
    require(pins == sorted(mapping["input_pin_map"]) and init == prediction["init"],
            "The routed LUT has different pins or INIT value")

    all_bits = set()
    expected_set = set()
    for entry, predicted in zip(mapping["entries"], prediction["entries"], strict=True):
        bits = expand(entry)
        require(bits == {tuple(coordinate) for coordinate in predicted},
                f"Vivado mask differs from the predicted frame coordinates for INIT {entry['init_bit']}")
        require(bits.isdisjoint(all_bits), "Two LUT entries share a configuration coordinate")
        all_bits.update(bits)
        if (init >> entry["init_bit"]) & 1 == entry["set_when_init_bit_is"]:
            expected_set.update(bits)
    require(len(all_bits) == 64, "Expected 64 distinct physical LUT storage bits")

    ref = xc7target.database(args.openxc7) / mapping["part"] / "part.yaml"
    bitstream = args.build / "design.bit"
    observed = frame_bits(args.openxc7 / "bin/bitread", ref, bitstream)
    mismatches = (observed & all_bits) ^ expected_set
    require(not mismatches, f"Open bitstream disagrees at {len(mismatches)} LUT coordinates")

    ledger["lut_crosscheck"] = {
        "scope": "The 64 LUT INIT coordinates for this routed cell",
        "result": "matches-vivado-derived-masks",
        "cell": cell["cell"],
        "bel": absolute_bel,
        "input_pin_map": pins,
        "init": f"{init:X}",
        "compared_positions": len(all_bits),
        "expected_set_positions": len(expected_set),
        "unexplained_positions": len(mismatches),
        "mapping_sha256": sha256(mapping_bytes).hexdigest(),
        "prediction_sha256": sha256(prediction_bytes).hexdigest(),
        "open_bitstream_sha256": sha256(bitstream.read_bytes()).hexdigest(),
        "frame_decoder_part_yaml_sha256": sha256(ref.read_bytes()).hexdigest(),
    }
    ledger_path.write_text(json.dumps(ledger, indent=2, sort_keys=True) + "\n")
    print(f"{cell['cell']} at {absolute_bel}: all 64 LUT configuration bits match the Vivado-derived masks.")


if __name__ == "__main__":
    main()
