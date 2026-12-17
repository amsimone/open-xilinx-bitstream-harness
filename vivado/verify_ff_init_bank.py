#!/usr/bin/env python3
"""Extract and verify flip-flop INIT and shared slice clock polarity bits."""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import route_counts
from ff_init_bank import BELS, FF_SLOTS, patterns, slot
from lut_bank import PART, digest
from verify_lut_bank import bit_numbers, changed_words, relative_coordinate, relative_text, report_mismatch, windows_by_word
from verify_ram_bank_transfer import read_frames
from verify_ram_reference import compact_masks
import xc7target


def read_bank(run, grid):
    report = json.loads((run / "requested.json").read_text())
    if report["part"] != PART:
        raise ValueError("Wrong part for the flip-flop bank")
    for field, name in (("placements_sha256", "placements.tsv"), ("patterns_sha256", "patterns.tsv"),
                        ("source_sha256", "ff_bank.v"), ("driver_sha256", "ff_init_bank_sweep.tcl")):
        if report[field] != digest(run / name):
            raise ValueError(f"{name} has changed since generating the flip-flop bank")
    choices = patterns(report["seed"])
    with (run / "patterns.tsv").open() as source:
        reader = csv.reader(source, delimiter="\t")
        expected = [[case, str(index), str(init), str(inverted)]
                    for case, values in choices.items() for index, (init, inverted) in enumerate(values)]
        if next(reader) != ["case", "slot", "init", "clock_inverted"] or list(reader) != expected:
            raise ValueError("The FF patterns do not match the recorded seed")
    tiles = {}
    sites = set()
    cells = set()
    with (run / "placements.tsv").open() as source:
        for item in csv.DictReader(source, delimiter="\t"):
            name, site, bel, index = item["tile"], item["site"], item["bel"], int(item["slot"])
            info = grid.gridinfo_at_tilename(name)
            if (site not in info.sites or item["tile_type"] != info.tile_type
                    or index != slot(site, bel) or item["cell"] in cells):
                raise ValueError(f"Incorrect placement {item}")
            tile = tiles.setdefault(name, {"type": info.tile_type, "geometry": info.bits[BlockType.CLB_IO_CLK],
                                           "slots": {}})
            if index in tile["slots"]:
                raise ValueError(f"Multiple FFs at {name}/{site}/{bel}")
            tile["slots"][index] = site, bel
            sites.add(site)
            cells.add(item["cell"])
    if (len(sites) != report["sites"] or len(cells) != report["flip_flops"]
            or any(set(tile["slots"]) != set(range(FF_SLOTS)) for tile in tiles.values())):
        raise ValueError("The bank does not cover every requested FF and slice")
    return report, choices, tiles, sites


def extract_model(tiles, baseline, differences, grid):
    owners = windows_by_word(tiles)
    codes = defaultdict(int)
    for name, words in differences.items():
        if name.startswith("init_"):
            plane = int(name.removeprefix("init_"))
            for (frame, word), mask in words.items():
                for bit in bit_numbers(mask):
                    codes[frame, word, bit] |= 1 << plane
    roles = defaultdict(dict)

    def add(kind, index, frame, word, bit):
        tile = owners.get((frame, word))
        if tile is None or (kind, index) in roles[tile]:
            raise ValueError(f"Unexpected or duplicate {kind} role at {frame:08x}:{word}:{bit}")
        geometry = tiles[tile]["geometry"]
        roles[tile][kind, index] = (frame - geometry.base_address, word - geometry.offset, bit,
                                    1 ^ ((baseline[frame][word] >> bit) & 1))

    for (frame, word, bit), code in codes.items():
        add("init", code - 1, frame, word, bit)
    for index, name in enumerate(("clock_even", "clock_odd")):
        for (frame, word), mask in differences[name].items():
            for bit in bit_numbers(mask):
                add("clock_inverted", index, frame, word, bit)

    templates = {}
    disagreements = []
    required = {("init", index) for index in range(FF_SLOTS)} | {
        ("clock_inverted", 0), ("clock_inverted", 1)
    }
    for tile, description in tiles.items():
        physical = roles[tile]
        if set(physical) != required or len({role[:3] for role in physical.values()}) != len(required):
            raise ValueError(f"Wrong dimensions for the recovered FF or clock mask at {tile}")
        encoded = {f"{kind}_{index:02d}": relative_text(role)
                   for (kind, index), role in sorted(physical.items())}
        tile_type = description["type"]
        if templates.setdefault(tile_type, encoded) != encoded:
            raise ValueError(f"Recovered {tile_type} controls differ at {tile}")
        info = grid.gridinfo_at_tilename(tile)
        mapper = grid.get_tile_segbits_at_tilename(tile)
        geometry = description["geometry"]
        for (kind, index), (minor, word, bit, when_set) in physical.items():
            slice_index = index // len(BELS) if kind == "init" else index
            site, bel = description["slots"][index if kind == "init" else index * len(BELS)]
            prefix = f"{tile_type}.{info.sites[site]}_X{slice_index}"
            if kind == "init":
                feature = f"{prefix}.{bel}.ZINI"
                value = not when_set
            else:
                feature = f"{prefix}.CLKINV"
                value = bool(when_set)
            expected = geometry.base_address + minor, (geometry.offset + word) * 32 + bit, value
            try:
                actual = [tuple(row) for _, row in mapper.feature_to_bits(info.bits, feature)]
            except KeyError:
                actual = []
            if actual != [expected]:
                disagreements.append({"tile": tile, "feature": feature, "observed": expected})
    return templates, disagreements


def case_model(tiles, templates, values, baseline=None):
    changes = defaultdict(int)
    selected = {f"init_{index:02d}" for index, (init, _) in enumerate(values) if init}
    selected.update(f"clock_inverted_{index:02d}" for index in range(2)
                    if values[index * len(BELS)][1])
    for tile in tiles.values():
        geometry = tile["geometry"]
        for name, coord in templates[tile["type"]].items():
            minor, word, bit, when_set = relative_coordinate(coord)
            frame, word = geometry.base_address + minor, geometry.offset + word
            if baseline is not None and (baseline[frame][word] >> bit) & 1 != 1 - when_set:
                raise ValueError(f"The zero setting did not transfer at {frame:08x}:{word}:{bit}")
            if name in selected:
                changes[frame, word] |= 1 << bit
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("extract", "predict", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    partroot = xc7target.database(args.openxc7)
    part = partroot / PART / "part.yaml"
    grid = Database(str(partroot), PART).grid()
    requested, cases, tiles, sites = read_bank(args.run, grid)
    prediction = {
        "part": PART, "positions": requested["positions"],
        "scope": "FDRE INIT per BEL and shared slice clock inversion with unchanged routes",
        "requested_sha256": digest(args.run / "requested.json"),
        "frame_decoder_part_yaml_sha256": digest(part),
        "verifier_sha256": digest(Path(__file__)),
    }
    marker = args.run / "transfer-prediction.json"
    if args.phase != "extract":
        if args.model is None:
            parser.error("Transfer prediction and verification require an extracted model")
        model = json.loads(args.model.read_text())
        if model["status"] != "controlled-ff-init-extracted":
            raise ValueError("Expected an accepted extracted FF INIT model")
        templates = model["templates"]
        # The templates are tile-relative, so a model extracted on another part can predict this one
        # when it covers every tile type in the bank.
        missing = {tile["type"] for tile in tiles.values()} - templates.keys()
        if missing:
            raise ValueError(f"The FF INIT model has no templates for {sorted(missing)}")
        prediction["model_sha256"] = digest(args.model)
        if model["part"] != PART:
            prediction["model_part"] = model["part"]
        if args.phase == "predict":
            full = case_model(tiles, templates, [(1, 1)] * FF_SLOTS)
            if sum(mask.bit_count() for mask in full.values()) != requested["positions"]:
                raise ValueError("Transfer prediction aliases physical FF positions")
            with marker.open("x") as stream:
                stream.write(json.dumps(prediction, indent=2, sort_keys=True) + "\n")
            print(f"Predicted {requested['positions']} FF and clock positions")
            return
        if prediction != json.loads(marker.read_text()):
            raise ValueError("The FF transfer inputs changed after recording the predictions")

    routes = route_counts(args.run / "route-status.rpt")
    bitread = args.openxc7 / "bin/bitread"
    zero = args.run / "zero.bit"
    baseline = read_frames(bitread, part, zero)
    prefixes = {}
    hashes = {"zero": digest(zero)}
    for name, values in cases.items():
        if name == "zero":
            continue
        bitstream = args.run / f"{name}.bit"
        actual = changed_words(baseline, read_frames(bitread, part, bitstream))
        hashes[name] = digest(bitstream)
        if args.phase == "extract" and name != "held_out":
            prefixes[name] = actual
            continue
        if args.phase == "extract":
            templates, disagreements = extract_model(tiles, baseline, prefixes, grid)
        report_mismatch(name, case_model(tiles, templates, values, baseline), actual)
        print(f"{name} matched all frame data")
    full = case_model(tiles, templates, [(1, 1)] * FF_SLOTS)
    physical = {(f"{frame:08x}", word, bit)
                for (frame, word), mask in full.items() for bit in bit_numbers(mask)}
    if len(physical) != requested["positions"]:
        raise ValueError("The recovered FF or clock masks have the wrong position count")
    report = {
        **prediction, "vivado": "2026.2", "vivado_build": "6713330",
        "tested_sites": sorted(sites), "flip_flops": requested["flip_flops"],
        "held_out_result": "exact-decoded-frame-data-match",
        "bitstreams_sha256": hashes, "checkpoint_sha256": digest(args.run / "bank.dcp"),
        "route_counts": routes, "controlled_frame_masks": compact_masks(physical),
    }
    if args.phase == "extract":
        report.update(status="controlled-ff-init-extracted", templates=templates,
                      project_xray_differences=disagreements)
    else:
        report.update(status="controlled-ff-init-transferred", transfer_prediction_sha256=digest(marker))
    (args.run / "ff-init-verification.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"Verified {len(physical)} positions across {len(sites)} slice sites")


if __name__ == "__main__":
    main()
