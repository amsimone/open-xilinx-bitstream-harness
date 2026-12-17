#!/usr/bin/env python3
"""Verify the Basys 3 LUT2 sweep and export its experimental mapping."""

import argparse
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import xc7target

FLIPS = ("flip0", "flip1", "flip2", "flip3")
FIXTURES = ("baseline", *FLIPS, "holdout", "board-reference")


def check(condition, message):
    if not condition:
        raise SystemExit(message)


def decode_bits(bitread, part_file, fixture):
    output = subprocess.check_output(
        [bitread, "-y", "-part_file", part_file, fixture], text=True
    )
    bits = set()
    for line in output.splitlines():
        if line.startswith("bit_"):
            _, frame, word, bit = line.split("_")
            bits.add((frame, int(word), int(bit)))
    check(bits, f"No configuration bits decoded from {fixture}")
    return bits


def read_fixtures(run_dir, codec):
    raw = {}
    fdri = {}
    with TemporaryDirectory(prefix="xc7-lut-sweep-") as directory:
        workspace = Path(directory)
        for name in FIXTURES:
            bitstream = run_dir / name / "lut_probe.bit"
            raw[name] = bitstream.with_suffix(".bin").read_bytes()
            output = workspace / f"{name}.data"
            for command, expected in (
                ("roundtrip", bitstream.read_bytes()),
                ("payload", raw[name]),
            ):
                subprocess.run([codec, command, bitstream, output], check=True)
                check(output.read_bytes() == expected, f"{name} failed {command}")
                output.unlink()
            subprocess.run([codec, "fdri", bitstream, output], check=True)
            fdri[name] = output.read_bytes()
    return raw, fdri


def verify_payload(raw, fdri, selected):
    baseline = raw["baseline"]
    base_fdri = fdri["baseline"]
    start = baseline.index(base_fdri)
    end = start + len(base_fdri)
    for name in (*FLIPS, "holdout"):
        check(len(fdri[name]) == len(base_fdri), f"{name} changed the FDRI size")
        check(raw[name] == baseline[:start] + fdri[name] + baseline[end:],
              f"{name} changed bytes outside the FDRI data")

    baseline_number = int.from_bytes(baseline, "big")
    predicted = baseline_number
    for name in selected:
        predicted ^= baseline_number ^ int.from_bytes(raw[name], "big")
    output = predicted.to_bytes(len(baseline), "big")
    check(output == raw["holdout"], "Predicted holdout differs from Vivado")
    check(fdri["board-reference"] == base_fdri, "CRC-on reference has different frame data")
    return output


def verify_mapping(frames, selected, baseline_init):
    baseline = frames["baseline"]
    predicted = baseline.copy()
    seen = set()
    mappings = []
    for index, name in enumerate(FLIPS):
        added = frames[name] - baseline
        removed = baseline - frames[name]
        delta = added | removed
        check(delta and seen.isdisjoint(delta), f"{name} is empty or overlaps another entry")
        expect_clear = bool(baseline_init & (1 << index))
        check(not (added if expect_clear else removed), f"{name} changed bits in the wrong direction")
        if name in selected:
            predicted.symmetric_difference_update(delta)
        seen.update(delta)
        masks = {}
        for frame, word, bit in sorted(delta):
            key = (frame, word)
            masks[key] = masks.get(key, 0) | (1 << bit)
        mappings.append({
            "init_bit": index,
            "configuration_bits": len(delta),
            "set_when_init_bit_is": 1,
            "words": [
                {"frame": f"0x{frame}", "word": word, "mask": f"0x{mask:08x}"}
                for (frame, word), mask in sorted(masks.items())
            ],
        })
    check(predicted == frames["holdout"], "Predicted frame bits differ from Vivado")
    check(frames["board-reference"] == baseline, "CRC-on reference has different decoded frame bits")
    return mappings


def verify_transfer(prediction_path, tilegrid_path, metadata, mappings, fdri):
    prediction_bytes = prediction_path.read_bytes()
    prediction = json.loads(prediction_bytes)
    # A cross-part prediction starts from a site on the source part, so the sweep's own starting site
    # on the target part is not comparable. The physical input pins must still match the source mapping.
    cross_part = "source_part" in prediction
    for key, value in (("part", metadata["part"]), ("site", metadata["loc"]),
                       ("source_site", None if cross_part else metadata.get("source_site")), ("bel", metadata["bel"])):
        if value is not None:
            check(prediction[key] == value, f"Transfer prediction has the wrong {key}")
    if cross_part:
        check(prediction.get("input_pin_map") == metadata.get("input_pin_map", "").split(),
              "The sweep's physical input pins differ from the source mapping")
    check(prediction["entries"] == mappings, "Observed frame coordinates or masks differ from prediction")

    tilegrid_bytes = tilegrid_path.read_bytes()
    check(sha256(tilegrid_bytes).hexdigest() == prediction["tilegrid_sha256"],
          "The transfer prediction used a different tile grid")
    tile = json.loads(tilegrid_bytes)[prediction["target_tile"]]
    window = tile["bits"]["CLB_IO_CLK"]
    first_frame = int(window["baseaddr"], 16)
    first_word = window["offset"]
    total = window["frames"] * window["words"] * 32
    base_data = int.from_bytes(fdri["baseline"], "big")
    for name, entry in zip(FLIPS, mappings, strict=True):
        for word in entry["words"]:
            check(first_frame <= int(word["frame"], 16) < first_frame + window["frames"] and
                  first_word <= word["word"] < first_word + window["words"],
                  f"{name} changed configuration bits outside the destination tile window")
        delta = base_data ^ int.from_bytes(fdri[name], "big")
        check(delta.bit_count() == entry["configuration_bits"],
              f"{name} has raw frame changes outside the decoded mapping")
    observed = sum(entry["configuration_bits"] for entry in mappings)
    return {
        "prediction_sha256": sha256(prediction_bytes).hexdigest(),
        "source_site": prediction["source_site"],
        **({"source_part": prediction["source_part"], "source_tilegrid_sha256": prediction["source_tilegrid_sha256"],
            "sweep_start_site": metadata.get("source_site")} if cross_part else {}),
        "source_mapping_sha256": prediction["source_mapping_sha256"],
        "source_tile": prediction["source_tile"],
        "target_tile": prediction["target_tile"],
        "tile_type": prediction["tile_type"],
        "tilegrid_sha256": prediction["tilegrid_sha256"],
        "tile_configuration_window": window,
        "coverage": {
            "legal_init_values": 16,
            "vivado_init_values_tested": len(FLIPS) + 2,
            "verified_truth_table_entries": len(mappings),
            "declared_truth_table_entries": 4,
            "tile_configuration_positions": total,
            "mapped_positions": observed,
            "verified_overhead_positions": 0,
            "observed_unexplained_positions": 0,
            "unobserved_positions": total - observed,
        },
    }


def vivado_elapsed_seconds(log_path):
    log = log_path.read_text(errors="replace")
    start = re.search(r"^[ \t]*[#*]+ Start of session at: (.+)$", log, re.MULTILINE)
    end = re.search(r"Exiting Vivado at (.+)\.\.\.$", log, re.MULTILINE)
    if start is None or end is None:
        return None
    fmt = "%a %b %d %H:%M:%S %Y"
    return int((datetime.strptime(end[1], fmt) - datetime.strptime(start[1], fmt)).total_seconds())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("codec", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--prediction", type=Path)
    args = parser.parse_args()
    run = args.run.resolve(strict=True)
    openxc7 = args.openxc7.resolve(strict=True)
    codec = args.codec.resolve(strict=True)
    metadata = dict(
        line.split("\t", 1) for line in (run / "experiment.tsv").read_text().splitlines()
    )
    check(metadata["part"] == xc7target.PART, f"This sweep expects the target part {xc7target.PART} (set XC7_PART)")
    baseline = int(metadata["baseline"].split("'h")[1], 16)
    holdout = int(metadata["holdout"].split("'h")[1], 16)
    for index, name in enumerate(FLIPS):
        actual = int(metadata[name].split("'h")[1], 16)
        check(actual == baseline ^ (1 << index), f"{name} did not toggle the expected INIT bit")
    selected = [name for index, name in enumerate(FLIPS) if (baseline ^ holdout) & (1 << index)]

    raw, fdri = read_fixtures(run, codec)
    predicted = verify_payload(raw, fdri, selected)
    part_file = xc7target.part_yaml(openxc7, metadata['part'])
    frames = {
        name: decode_bits(openxc7 / "bin/bitread", part_file, run / name / "lut_probe.bit")
        for name in FIXTURES
    }
    mappings = verify_mapping(frames, selected, baseline)
    input_manifest = (run / "inputs.sha256").read_text().splitlines()

    report = {
        "part": metadata["part"],
        "site": metadata["loc"],
        "bel": metadata["bel"],
        "feature": "LUT2.INIT",
        "scope": "The routed Basys 3 LUT probe placement and input routing" if metadata["part"] == xc7target.DEFAULT_PART
        else f"The routed {metadata['part']} LUT probe placement and input routing",
        "status": "held-out-verified",
        "vivado": {"version": metadata["vivado"], "build": int(metadata["vivado_build"])},
        "experiment": {
            "driver": "vivado/lut_sweep.tcl",
            "driver_sha256": input_manifest[1].split()[0],
            "routed_checkpoint_sha256": input_manifest[0].split()[0],
            "frame_address_reference": {
                "tool": "Project X-Ray bitread",
                "part_yaml_sha256": sha256(part_file.read_bytes()).hexdigest(),
            },
            "init_values": {name: metadata[name] for name in FIXTURES[:-1]},
            "raw_sha256": {name: sha256(value).hexdigest() for name, value in raw.items()},
            "holdout_matches_vivado_raw_byte_for_byte": True,
        },
        "entries": mappings,
    }
    if "input_pin_map" in metadata:
        report["input_pin_map"] = metadata["input_pin_map"].split()
    relocated = run / "relocated.dcp"
    if relocated.is_file():
        report["experiment"]["relocated_checkpoint_sha256"] = sha256(relocated.read_bytes()).hexdigest()
    if args.prediction:
        tilegrid = xc7target.tilegrid(openxc7)
        report["transfer"] = verify_transfer(args.prediction, tilegrid, metadata, mappings, fdri)
        report["status"] = "transfer-verified"
        report["experiment"]["vivado_elapsed_seconds"] = vivado_elapsed_seconds(run / "vivado.log")
        print(f"All predicted LUT masks matched at {metadata['loc']}")
    (run / "predicted-holdout.bin").write_bytes(predicted)
    (run / "lut2-init-mapping.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"{len(FIXTURES)} Vivado .bit round trips and .bin payload comparisons passed")
    print("Configuration bits per INIT entry:", [entry["configuration_bits"] for entry in mappings])
    print(f"Predicted {len(predicted):,}-byte holdout matches Vivado byte for byte")


if __name__ == "__main__":
    main()
