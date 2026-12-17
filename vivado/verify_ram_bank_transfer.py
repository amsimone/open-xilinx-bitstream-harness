#!/usr/bin/env python3
"""Transfer the recovered RAMB36E1 INIT map and verify whole frame images."""

import argparse
from collections import defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import route_counts
from ram_init_matrix import INIT_BITS, PART, PROPERTIES, patterns
import xc7target


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read_frames(bitread, part, bitstream):
    with TemporaryDirectory(prefix="xc7-frame-image-") as directory:
        output = Path(directory) / "frames.txt"
        subprocess.run([bitread, "-part_file", part, "-o", output, bitstream],
                       stdout=subprocess.PIPE, check=True)
        blocks = output.read_text().split(".frame ")
    if blocks[0].strip():
        raise ValueError(f"Unexpected bitread header in {bitstream}")
    frames = {}
    for block in blocks[1:]:
        address, *words = block.split()
        address = int(address, 16)
        if address in frames or len(words) != 101:
            raise ValueError(f"Duplicate frame or invalid frame size in {bitstream}")
        frames[address] = [int(word, 16) for word in words]
    expected = xc7target.frame_count(part)
    if len(frames) != expected:
        raise ValueError(f"Expected all {expected} frames of the part in {bitstream}; got {len(frames)}")
    return frames


def read_site_windows(grid, sites):
    sites = set(sites)
    result = {}
    for name in grid.tiles():
        info = grid.gridinfo_at_tilename(name)
        for site in sites & info.sites.keys():
            result[site] = (name, info.bits[BlockType.BLOCK_RAM])
    if result.keys() != sites:
        raise ValueError(f"No X-Ray block RAM windows for {sorted(sites - result.keys())}")
    return result


def load_model(args, prediction):
    database = xc7target.database(args.openxc7)
    part = database / PART / "part.yaml"
    source = args.extraction / "ram-init-evidence.json"
    mapping = args.extraction / "init-coordinate-map.tsv"
    evidence = json.loads(source.read_text())
    if evidence["experiment"]["mapping_sha256"] != digest(mapping):
        raise ValueError("The INIT map differs from the verified extraction")
    if evidence["experiment"]["frame_decoder_part_yaml_sha256"] != digest(part):
        raise ValueError("The part layout differs from the verified extraction")
    grid = Database(str(database), PART).grid()
    origin = evidence["site"]
    windows = read_site_windows(grid, [origin, *prediction["sites"]])
    _, base = windows[origin]

    model = []
    coords = set()
    with mapping.open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            minor = int(row["frame"], 16) - base.base_address
            word = int(row["word"]) - base.offset
            bit = int(row["frame_bit"])
            model.append((PROPERTIES.index(row["property"]), int(row["bit"]), minor, word, bit))
            coords.add((minor, word, bit))
    if len(model) != INIT_BITS or len(coords) != INIT_BITS or len({entry[:2] for entry in model}) != INIT_BITS:
        raise ValueError("The extracted map must cover every RAMB36E1 INIT bit exactly once")
    for site in prediction["sites"]:
        _, window = windows[site]
        if window.frames != base.frames or window.words != base.words:
            raise ValueError(f"Transfer geometry differs from the extracted site at {site}")
    return model, windows, source, part


def masks_for_case(model, words):
    mask = defaultdict(int)
    for prop, bit, minor, word, frame_bit in model:
        if (words[prop] >> bit) & 1:
            mask[minor, word] |= 1 << frame_bit
    return mask


def relocate(relative, geometries):
    addresses = defaultdict(int)
    for geometry in geometries:
        for (minor, word), mask in relative.items():
            loc = geometry.base_address + minor, geometry.offset + word
            if addresses[loc] & mask:
                raise ValueError(f"Two RAM sites overlap at {loc}")
            addresses[loc] |= mask
    return addresses


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("predict", "verify"))
    parser.add_argument("extraction", type=Path)
    parser.add_argument("sweep", type=Path)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    run = args.sweep
    matrix = json.loads((run / "prediction.json").read_text())
    if (matrix["part"] != PART or matrix["checkpoint_sha256"] != digest(args.checkpoint)
            or matrix["driver_sha256"] != digest(run / "ram_init_sweep.tcl")
            or matrix["matrix_sha256"] != digest(run / "matrix.tsv")
            or matrix["site_list_sha256"] != digest(run / "sites.txt")
            or matrix["sites"] != (run / "sites.txt").read_text().splitlines()):
        raise ValueError("Transfer checkpoint, driver, matrix or placement list changed")
    model, windows, source, part = load_model(args, matrix)
    geometries = [windows[site][1] for site in matrix["sites"]]
    complete = masks_for_case(model, [(1 << 256) - 1] * len(PROPERTIES))
    covered = relocate(complete, geometries)
    positions = sum(mask.bit_count() for mask in covered.values())
    transfer = {
        "part": PART, "sites": matrix["sites"], "positions": positions,
        "extraction_record_sha256": digest(source), "matrix_prediction_sha256": digest(run / "prediction.json"),
        "prjxray_part_yaml_sha256": digest(part), "verifier_sha256": digest(Path(__file__)),
        "expected": "All coded bit planes and the held-out frame data transfer without collateral changes.",
    }
    transfer_file = run / "transfer-prediction.json"
    if args.phase == "predict":
        with transfer_file.open("x") as stream:
            stream.write(json.dumps(transfer, indent=2, sort_keys=True) + "\n")
        print(f"Recorded a transfer prediction for {positions} positions across {len(geometries)} sites")
        return
    if transfer != json.loads(transfer_file.read_text()):
        raise ValueError("The measured transfer differs from the prediction inputs")

    route = route_counts(run / "route-status.rpt")
    bitread = args.openxc7 / "bin/bitread"
    baseline = read_frames(bitread, part, run / "zero.bit")
    if any(baseline[frame][word] & bits for (frame, word), bits in covered.items()):
        raise ValueError("The zero pattern left set bits in the transferred INIT masks")
    hashes = {"zero": digest(run / "zero.bit")}
    for case, values in patterns(matrix["seed"]).items():
        if case == "zero":
            continue
        image = run / f"{case}.bit"
        observed = read_frames(bitread, part, image)
        if observed.keys() != baseline.keys():
            raise ValueError(f"{case} has different frame addresses from the zero pattern")
        expected = relocate(masks_for_case(model, values), geometries)
        mismatches = sum(
            (before ^ after ^ expected.get((frame, word), 0)).bit_count()
            for frame in baseline
            for word, (before, after) in enumerate(zip(baseline[frame], observed[frame]))
        )
        if mismatches:
            raise ValueError(f"{case} differs from the prediction at {mismatches} frame positions")
        hashes[case] = digest(image)
        print(f"{case} matched all frame data", flush=True)

    ranges = [
        {"site": site, "tile": windows[site][0], "first": f"{window.base_address:08x}",
         "frames": window.frames, "word_offset": window.offset}
        for site, window in zip(matrix["sites"], geometries)
    ]
    word_masks = defaultdict(dict)
    for (minor, word), mask in complete.items():
        word_masks[minor][word] = f"{mask:08x}"
    if len({tuple(sorted(words.items())) for words in word_masks.values()}) != 1:
        raise ValueError("The verified INIT mask depends on the frame minor")
    if set(word_masks) != set(range(geometries[0].frames)):
        raise ValueError("The verified INIT positions do not span each tile's frame range")
    report = {
        **transfer, "status": "ram-init-transfer-verified",
        "vivado": "2026.2", "vivado_build": "6713330", "route_counts": route,
        "transfer_prediction_sha256": digest(transfer_file), "bitstreams_sha256": hashes,
        "tile_windows": ranges,
        "relative_word_masks": word_masks[0],
        "result": "All 16 coded planes and the independent held-out pattern matched across the whole device frame image.",
    }
    (run / "transfer-verification.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"Verified all {positions} INIT positions across {len(geometries)} sites")


if __name__ == "__main__":
    main()
