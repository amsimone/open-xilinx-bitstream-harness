#!/usr/bin/env python3
"""Recover and transfer LUT6 INIT roles using complete frame comparisons."""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import route_counts
from lut_bank import BELS, PART, PIN_MAP, PLANES, ROLE_BITS, SLOTS, digest, patterns
from verify_ram_bank_transfer import read_frames
import xc7target


def site_slot(site, bel):
    x = int(site.removeprefix("SLICE_X").split("Y")[0])
    return (x % 2) * len(BELS) + BELS.index(bel)


def relative_text(coord):
    minor, word, bit, when_set = coord
    return f"{minor:02d}_{word:02d}_{bit:02d}_{when_set}"


def relative_coordinate(value):
    return tuple(map(int, value.split("_")))


def read_bank(run, grid):
    requested_file = run / "requested.json"
    requested = json.loads(requested_file.read_text())
    if requested["part"] != PART or requested["pin_map"] != PIN_MAP:
        raise ValueError("Wrong part or physical input settings for the LUT bank")
    for field, name in (("placements_sha256", "placements.tsv"), ("patterns_sha256", "patterns.tsv"),
                        ("source_sha256", "lut_bank.v"), ("driver_sha256", "lut_bank_sweep.tcl")):
        if requested[field] != digest(run / name):
            raise ValueError(f"{name} has changed since preparing the banks")
    expected_order = []
    for case, words in patterns(requested["seed"]).items():
        for slot, word in enumerate(words):
            expected_order.append((case, str(slot), f"64'h{word:016x}"))
    with (run / "patterns.tsv").open() as source:
        choices = csv.reader(source, delimiter="\t")
        if next(choices) != ["case", "slot", "init"] or [tuple(row) for row in choices] != expected_order:
            raise ValueError("The coded patterns differ from the recorded seed")

    tiles = {}
    cells = set()
    with (run / "placements.tsv").open() as source:
        for row in csv.DictReader(source, delimiter="\t"):
            tile, site, bel = row["tile"], row["site"], row["bel"]
            info = grid.gridinfo_at_tilename(tile)
            geometry = info.bits[BlockType.CLB_IO_CLK]
            if (site not in info.sites or row["tile_type"] != info.tile_type
                    or int(row["configuration_row"]) != geometry.base_address >> 17):
                raise ValueError(f"Unexpected tile grid placement for {tile}:{site}")
            if row["cell"] in cells:
                raise ValueError(f"Duplicate cell {row['cell']}")
            cells.add(row["cell"])
            tile_record = tiles.setdefault(tile, {"type": info.tile_type, "geometry": geometry, "slots": {}})
            slot = site_slot(site, bel)
            if slot in tile_record["slots"]:
                raise ValueError(f"Duplicate LUT slot in {tile}")
            tile_record["slots"][slot] = (site, bel)
    if (len(cells) != requested["luts"] or len(cells) * ROLE_BITS != requested["positions"]
            or {slot for tile in tiles.values() for slot in tile["slots"]} != set(range(SLOTS))):
        raise ValueError("Incomplete LUT placement inventory")
    return requested, tiles


def changed_words(baseline, actual):
    if baseline.keys() != actual.keys():
        raise ValueError("The mutation stream contains different frame addresses")
    return {
        (frame, word): before ^ after
        for frame, values in baseline.items()
        for word, (before, after) in enumerate(zip(values, actual[frame]))
        if before != after
    }


def bit_numbers(mask):
    while mask:
        low = mask & -mask
        yield low.bit_length() - 1
        mask ^= low


def read_results(run, requested, bitread, part):
    pins = run / "pins.tsv"
    with pins.open() as source:
        measured = {row["logical_pin"]: (row["physical_pin"], int(row["count"]))
                    for row in csv.DictReader(source, delimiter="\t")}
    required = {f"I{i}": (f"A{i + 1}", requested["luts"]) for i in range(6)}
    if measured != required:
        raise ValueError("The measured BEL pin connections differ from the locked mapping")
    route = route_counts(run / "route-status.rpt")
    base = read_frames(bitread, part, run / "zero.bit")
    hashes = {"zero": digest(run / "zero.bit")}
    for case in patterns(requested["seed"]):
        if case == "zero":
            continue
        path = run / f"{case}.bit"
        actual = read_frames(bitread, part, path)
        hashes[case] = digest(path)
        yield case, base, changed_words(base, actual), hashes, route


def windows_by_word(tiles):
    windows = {}
    for tile, description in tiles.items():
        geometry = description["geometry"]
        for frame in range(geometry.base_address, geometry.base_address + geometry.frames):
            for word in range(geometry.offset, geometry.offset + geometry.words):
                if (frame, word) in windows:
                    raise ValueError(f"Two LUT tile windows overlap at {frame:08x}:{word}")
                windows[frame, word] = tile
    return windows


def extract_templates(tiles, signatures, baseline, grid):
    templates = defaultdict(dict)
    tile_roles = defaultdict(dict)
    windows = windows_by_word(tiles)
    for (frame, word, bit), label in signatures.items():
        tile = windows.get((frame, word))
        if tile is None:
            raise ValueError(f"LUT INIT changed data outside the selected tiles at {frame:08x}:{word}:{bit}")
        entry = tiles[tile]
        slot, init = divmod(label - 1, ROLE_BITS)
        if slot not in entry["slots"] or (slot, init) in tile_roles[tile]:
            raise ValueError(f"Duplicate or unexpected INIT signature {label} in {tile}")
        geometry = entry["geometry"]
        tile_roles[tile][slot, init] = (
            frame - geometry.base_address, word - geometry.offset, bit,
            1 ^ ((baseline[frame][word] >> bit) & 1),
        )

    differences = []
    for tile, entry in tiles.items():
        mapper = grid.get_tile_segbits_at_tilename(tile)
        info = grid.gridinfo_at_tilename(tile)
        geometry = entry["geometry"]
        for slot, (site, bel) in entry["slots"].items():
            roles = [tile_roles[tile][slot, bit] for bit in range(ROLE_BITS)]
            encoded = list(map(relative_text, roles))
            if templates[entry["type"]].setdefault(str(slot), encoded) != encoded:
                raise ValueError(f"LUT slot {slot} disagrees with the extracted {entry['type']} template")
            feature = f"{entry['type']}.{info.sites[site]}_X{slot // 4}.{bel[0]}LUT.INIT"
            for index, (minor, word, bit, when_set) in enumerate(roles):
                expected = (geometry.base_address + minor, (geometry.offset + word) * 32 + bit, bool(when_set))
                try:
                    matches = list(mapper.feature_to_bits(info.bits, feature, index))
                except KeyError:
                    matches = []
                if [tuple(value) for _, value in matches] != [expected]:
                    differences.append((tile, feature, index))
    return dict(templates), differences


def case_model(tiles, templates, values, baseline=None):
    expected = defaultdict(int)
    for entry in tiles.values():
        geometry = entry["geometry"]
        for slot in entry["slots"]:
            for index, position in enumerate(templates[entry["type"]][str(slot)]):
                minor, word, bit, when_set = relative_coordinate(position)
                if not (0 <= minor < geometry.frames and 0 <= word < geometry.words
                        and 0 <= bit < 32 and when_set in {0, 1}):
                    raise ValueError("Template coordinate does not fit the target tile")
                location = geometry.base_address + minor, geometry.offset + word
                frame, frame_word = location
                if baseline is not None and ((baseline[frame][frame_word] >> bit) & 1) != 1 - when_set:
                    raise ValueError(f"Zero INIT polarity does not transfer at {frame:08x}:{frame_word}:{bit}")
                if (values[slot] >> index) & 1:
                    expected[location] |= 1 << bit
    return expected


def report_mismatch(case, expected, observed):
    count = sum((expected.get(key, 0) ^ observed.get(key, 0)).bit_count()
                for key in expected.keys() | observed.keys())
    if count:
        raise ValueError(f"{case} differs from the predicted whole frame image at {count} positions")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("extract", "predict", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    grid = Database(str(root), PART).grid()
    run = args.run
    requested, tiles = read_bank(run, grid)
    cases = patterns(requested["seed"])
    prediction = {
        "part": PART, "scope": "LUT6 INIT at the nominated sites and fixed physical input pin mapping",
        "placements_sha256": requested["placements_sha256"],
        "requested_sha256": digest(run / "requested.json"),
        "frame_decoder_part_yaml_sha256": digest(part),
        "tilegrid_sha256": digest(root / Database(str(root), PART).fabric / "tilegrid.json"),
        "verifier_sha256": digest(Path(__file__)),
        "positions": requested["positions"],
    }
    if args.phase != "extract":
        if args.model is None:
            parser.error("Transfer prediction and verification require --model")
        model = json.loads(args.model.read_text())
        if model["pin_map"] != PIN_MAP:
            raise ValueError("Transfer model uses a different pin mapping")
        templates = model["templates"]
        # The templates are tile-relative, so a model extracted on another part can predict this one
        # when it covers every tile type in the bank.
        missing = {entry["type"] for entry in tiles.values()} - templates.keys()
        if missing:
            raise ValueError(f"The LUT INIT model has no templates for {sorted(missing)}")
        prediction["model_sha256"] = digest(args.model)
        if model["part"] != PART:
            prediction["model_part"] = model["part"]
        coverage = case_model(tiles, templates, [(1 << ROLE_BITS) - 1] * SLOTS)
        if sum(mask.bit_count() for mask in coverage.values()) != requested["positions"]:
            raise ValueError("The transfer prediction aliases physical LUT INIT roles")
        recorded = run / "transfer-prediction.json"
        if args.phase == "predict":
            with recorded.open("x") as stream:
                stream.write(json.dumps(prediction, indent=2, sort_keys=True) + "\n")
            print(f"Predicted {requested['positions']} positions in {run}")
            return
        if prediction != json.loads(recorded.read_text()):
            raise ValueError("Transfer inputs changed after recording the prediction")

    signatures = defaultdict(int)
    comparison = None
    for case, baseline, observed, hashes, routes in read_results(run, requested, args.openxc7 / "bin/bitread", part):
        if args.phase == "extract" and case != "held_out":
            plane = int(case.removeprefix("plane_"))
            if plane >= PLANES:
                raise ValueError(f"Unexpected code plane {case}")
            for (frame, word), mask in observed.items():
                for bit in bit_numbers(mask):
                    signatures[frame, word, bit] |= 1 << plane
            continue
        if args.phase == "extract":
            if len(signatures) != requested["positions"]:
                raise ValueError(f"Expected {requested['positions']} changed positions, found {len(signatures)}")
            templates, differences = extract_templates(tiles, signatures, baseline, grid)
            comparison = {"compared_positions": len(signatures), "differing_roles": differences}
        expected = case_model(tiles, templates, cases[case], baseline)
        report_mismatch(case, expected, observed)
        print(f"{case} matched all frame data", flush=True)

    report = {
        **prediction, "vivado": "2026.2", "vivado_build": "6713330", "pin_map": PIN_MAP,
        "checkpoint_sha256": digest(run / "bank.dcp"),
        "pin_evidence_sha256": digest(run / "pins.tsv"), "route_counts": routes,
        "bitstreams_sha256": hashes, "site_count": requested["sites"],
        "tile_slots": {tile: sorted(entry["slots"]) for tile, entry in sorted(tiles.items())},
        "held_out": "exact-decoded-frame-data-match",
    }
    if args.phase == "extract":
        report.update(status="lut-init-bank-extracted", templates=templates, project_xray_comparison=comparison)
        output = "lut-init-model.json"
    else:
        report.update(status="lut-init-bank-verified", transfer_prediction_sha256=digest(recorded))
        output = "lut-init-transfer.json"
    (run / output).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"Verified {requested['positions']} LUT INIT positions in {len(tiles)} tiles")


if __name__ == "__main__":
    main()
