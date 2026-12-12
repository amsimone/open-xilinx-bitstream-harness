#!/usr/bin/env python3
"""Encode measured differential output standard mixtures in a private build database."""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from prjxray.db import Database
from prjxray.grid_types import BlockType

from prjxray_corrections import PART, digest, populate_overlay


OVERLAY = "differential-artix7"
MANIFEST = f"{OVERLAY}/overlay.json"
RECORDS = (
    "basys3-io-differential-standard-slots.json",
    "basys3-io-differential-standard-slots-bank34.json",
    "basys3-io-differential-standard-slots-mini-lvds.json",
)
ALTERNATE_STANDARDS = {"RSDS_25", "PPDS_25", "MINI_LVDS_25"}
PSEUDO_STANDARDS = {"DIFF_HSTL_I", "DIFF_HSTL_II", "DIFF_SSTL15", "DIFF_SSTL15_R"}
PSEUDO_RECORD = "basys3-io-pseudo-differential-output-encoding.json"
TRUE_BASELINE_RECORD = "basys3-io-true-differential-baseline.json"
DRIVE = "IOB_Y0.LVDS_25.DRIVE.I_FIXED"
OUTPUT = "IOB_Y0.LVDS_25.OUT"
TRUE_INPUT_ONLY = "IOB_Y1.LVCMOS12_LVCMOS15_LVCMOS18_LVCMOS25_LVCMOS33_LVDS_25_LVTTL_SSTL135_SSTL15_TMDS_33.IN_ONLY"
SLEW = "LVCMOS12_LVCMOS15_LVCMOS18_LVCMOS25_LVCMOS33_LVTTL_SSTL135_SSTL15.SLEW.SLOW"
SSTL_DRIVE = "LVCMOS15_SSTL15.DRIVE.I16_I_FIXED"
STEPDOWN = "LVCMOS12_LVCMOS15_LVCMOS18_SSTL135_SSTL15.STEPDOWN"
BANK_FEATURES = ("ONLY_DIFF_IN_USE", "LVDS_25_IN_USE")


def database_for_run(run, base, expected, *, downstream_fasm=False):
    manifest = run / MANIFEST
    if expected is None:
        if manifest.exists():
            raise ValueError("Open build metadata is missing its differential output correction")
        return base
    if digest(manifest) != expected:
        raise ValueError("The differential output manifest differs from the open build metadata")
    record = json.loads(manifest.read_text())
    root = run / OVERLAY
    for relative, expected_hash in record["artifacts_sha256"].items():
        if digest(run / relative) != expected_hash:
            raise ValueError(f"Differential output assembly input changed at {relative}")
    intermediate = record["artifacts_sha256"].get("differential.fasm")
    if intermediate and not downstream_fasm and digest(run / "design.fasm") != intermediate:
        raise ValueError("The differential output assembly FASM changed")
    for filename, expected_hash in record["tables_sha256"].items():
        if digest(root / filename) != expected_hash:
            raise ValueError(f"Differential output assignment table changed at {filename}")
    return root


def matched_cases(routed, base, definitions):
    module, = json.loads(routed.read_text())["modules"].values()
    pads = {cell["attributes"]["PACKAGE_PIN"]: cell["attributes"] for cell in module["cells"].values()
            if cell["type"] == "PAD" and "PACKAGE_PIN" in cell["attributes"]}
    active = {pin for pin, attr in pads.items() if attr.get("X_IO_DIR") == "OUT"
              and attr.get("IOSTANDARD") in ALTERNATE_STANDARDS | PSEUDO_STANDARDS}
    lvds = {pin for pin, attr in pads.items() if attr.get("X_IO_DIR") == "OUT" and attr.get("IOSTANDARD") == "LVDS_25"}
    baseline_path = definitions / TRUE_BASELINE_RECORD
    if not active and (not lvds or not baseline_path.is_file()):
        return {}
    with (base / PART / "package_pins.csv").open() as source:
        bank_of = {row["pin"]: row["bank"] for row in csv.DictReader(source)}
    by_bank = defaultdict(set)
    for pin in pads:
        by_bank[bank_of[pin]].add(pin)
    part_hash = digest(base / PART / "part.yaml")
    records = []
    has_alternate = any(pads[pin]["IOSTANDARD"] in ALTERNATE_STANDARDS for pin in active)
    baseline = None
    if (lvds or has_alternate) and baseline_path.is_file():
        baseline = json.loads(baseline_path.read_text())
        if (baseline["part"] != PART or baseline["part_yaml_sha256"] != part_hash
                or baseline["status"] != "controlled-io-true-differential-baseline-verified"):
            raise ValueError(f"Unexpected true differential baseline evidence in {baseline_path}")
        for bank in baseline["banks"].values():
            modes = ["LVDS_25"] * len(bank["pins_by_pair"])
            records.append((baseline_path, {**bank, "true_baseline": baseline_path,
                                           "cases": {"lvds25": {"modes": modes, "predicted": {}}}}))
    if has_alternate:
        for name in RECORDS:
            path = definitions / name
            record = json.loads(path.read_text())
            if (record["part"] != PART or record["status"] != "controlled-io-differential-slots-verified"
                    or record["part_yaml_sha256"] != part_hash):
                raise ValueError(f"Unexpected differential output evidence in {path}")
            if baseline:
                if baseline["source_models_sha256"].get(name) != digest(path):
                    raise ValueError(f"The true differential baseline uses a different {name}")
                record["true_baseline"] = baseline_path
            records.append((path, record))
    if any(pads[pin]["IOSTANDARD"] in PSEUDO_STANDARDS for pin in active):
        path = definitions / PSEUDO_RECORD
        record = json.loads(path.read_text())
        if (record["part"] != PART or record["status"] != "controlled-io-pseudo-differential-output-encoding-verified"
                or record["part_yaml_sha256"] != part_hash or record["relative_frames"] != [38, 39]):
            raise ValueError(f"Unexpected pseudo-differential output evidence in {path}")
        for bank in record["banks"].values():
            records.append((path, {**bank, "absolute_output_fields": record["relative_set_fields"],
                                   "relative_frames": record["relative_frames"]}))
    models = {}
    for path, record in records:
        pins = {pin for pair in record["pins_by_pair"] for pin in pair}
        bank, = {bank_of[pin] for pin in pins}
        if pins != by_bank[bank] or not pins & (active | lvds):
            continue
        pairs = [(pads[first], pads[second]) for first, second in record["pins_by_pair"]]
        if any(pos.get("X_IO_DIR") != "OUT" or neg.get("X_IO_DIR") != "OUT"
               or pos.get("IOSTANDARD") != neg.get("IOSTANDARD") for pos, neg in pairs):
            if pins & active:
                raise ValueError(f"Unexpected differential output pairs in Bank {bank}")
            continue
        modes = [pos.get("IOSTANDARD") for pos, _ in pairs]
        for case, measurement in record["cases"].items():
            if modes == measurement["modes"]:
                if bank in models:
                    raise ValueError(f"Duplicate differential output evidence for Bank {bank}")
                models[bank] = path, record, case, measurement
    missing = {bank_of[pin] for pin in active} - models.keys()
    if missing:
        raise ValueError(f"No verified alternate differential output case for Bank {', '.join(sorted(missing))}")
    return models


def window_coordinate(window, coord):
    frame, word, bit = coord
    minor = frame - window.base_address
    offset = word - window.offset
    if 0 <= minor < window.frames and 0 <= offset < window.words:
        return minor, offset * 32 + bit
    return None


def add_assignment(grid, tile, key, source_features, requested, tables):
    info = grid.gridinfo_at_tilename(tile)
    window = info.bits[BlockType.CLB_IO_CLK]
    mapper = grid.get_tile_segbits_at_tilename(tile)
    assignments = {}
    for feature in source_features:
        for _, bit in mapper.feature_to_bits(info.bits, f"{info.tile_type}.{feature}"):
            coord = bit.word_column, bit.word_bit // 32, bit.word_bit % 32
            old = assignments.setdefault(coord, bit.isset)
            if old != bit.isset:
                raise ValueError(f"Conflicting differential baseline assignments at {tile}.{feature}")
    changed = {coord: value for coord, value in requested.items() if window_coordinate(window, coord) is not None}
    assignments.update(changed)
    name = f"{info.tile_type}.{key}"
    line = [name]
    for coord, value in sorted(assignments.items()):
        minor, bit = window_coordinate(window, coord)
        line.append(f"{'' if value else '!'}{minor:02d}_{bit:02d}")
    table = tables[f"segbits_{info.tile_type.lower()}.db"]
    fields = " ".join(line)
    if table.setdefault(name, fields) != fields:
        raise ValueError(f"Differential output assignments disagree for {name}")
    return set(changed)


def bank_io_tile(grid, tile):
    window = grid.gridinfo_at_tilename(tile).bits[BlockType.CLB_IO_CLK]
    matches = []
    for name in grid.tiles():
        if name.startswith("HCLK_IOI3_"):
            bank_window = grid.gridinfo_at_tilename(name).bits.get(BlockType.CLB_IO_CLK)
            if bank_window is not None and bank_window.base_address == window.base_address:
                matches.append(name)
    owner, = matches
    return owner


def correct_pseudo_output(grid, features, record, modes, remove, append, tables):
    for tile, mode in zip(record["tiles_by_pair"], modes):
        window = grid.gridinfo_at_tilename(tile).bits[BlockType.CLB_IO_CLK]
        expected = {f"{tile}.IOB_Y{index}.{SLEW}" for index in (0, 1)}
        if mode == "DIFF_SSTL15":
            expected.update(f"{tile}.IOB_Y{index}.{field}" for index in (0, 1) for field in (SSTL_DRIVE, STEPDOWN))
        if f"{tile}.OUT_DIFF" not in features or not expected <= features:
            raise ValueError(f"Unexpected upstream pseudo-differential output features in {tile}")
        set_fields = set(record["absolute_output_fields"][mode])
        assignments = {(window.base_address + minor, window.offset + offset // 32, offset % 32):
                       f"{minor:02d}_{offset:02d}" in set_fields
                       for minor in record["relative_frames"] for offset in range(window.words * 32)}
        key = f"IOB_Y0.{mode}.MEASURED_OUTPUT"
        if add_assignment(grid, tile, key, (), assignments, tables) != assignments.keys():
            raise ValueError(f"Pseudo-differential output fields are outside {tile}")
        remove.update(expected)
        append.add(f"{tile}.{key}")
    remove.add(f"{bank_io_tile(grid, record['tiles_by_pair'][0])}.STEPDOWN")


def corrected_fasm(grid, original, models):
    features = {line.partition("#")[0].strip() for line in original.splitlines()}
    remove = set()
    append = set()
    tables = defaultdict(dict)
    for _, record, _, measurement in models.values():
        modes = measurement["modes"]
        if "absolute_output_fields" in record:
            correct_pseudo_output(grid, features, record, modes, remove, append, tables)
            continue
        expected = {}
        for name, value in measurement["predicted"].items():
            frame, word, bit = name.split("_")
            expected[int(frame, 16), int(word), int(bit)] = bool(value)
        primary = modes[0]
        accounted = set()
        for tile, mode in zip(record["tiles_by_pair"], modes):
            lvds = {f"{tile}.{feature}" for feature in (DRIVE, OUTPUT)}
            fallback = {f"{tile}.IOB_Y{index}.{SLEW}" for index in (0, 1)}
            want = lvds if mode == "LVDS_25" else fallback
            if f"{tile}.OUT_DIFF" not in features or (features & (lvds | fallback)) != want:
                raise ValueError(f"Unexpected upstream differential output features in {tile}")
            slot = "PRIMARY" if mode == primary else "SECONDARY"
            key = f"IOB_Y0.{mode}.{slot}_OUTPUT"
            accounted.update(add_assignment(grid, tile, key, (DRIVE, OUTPUT), expected, tables))
            remove.update(want)
            append.add(f"{tile}.{key}")
            if "true_baseline" in record:
                remove.add(f"{tile}.OUT_DIFF")
                append.add(f"{tile}.{TRUE_INPUT_ONLY}")
        tile = bank_io_tile(grid, record["tiles_by_pair"][0])
        standards = [primary, *sorted(set(modes) - {primary})]
        key = ".".join(("DIFFERENTIAL_OUTPUT", *standards))
        accounted.update(add_assignment(grid, tile, key, BANK_FEATURES, expected, tables))
        if accounted != expected.keys():
            raise ValueError("The verified differential output model contains positions outside its tile windows")
        remove.update(f"{tile}.{feature}" for feature in BANK_FEATURES)
        append.add(f"{tile}.{key}")
    lines = [line for line in original.splitlines() if line.partition("#")[0].strip() not in remove]
    lines.extend(sorted(append))
    return "\n".join(lines) + "\n", tables


def prepare(run, base, definitions):
    routed = run / "routed.json"
    selected = matched_cases(routed, base, definitions)
    if not selected:
        return base
    manifest_path = run / MANIFEST
    proofs = {path for path, _, _, _ in selected.values()}
    proofs.update(record["true_baseline"] for _, record, _, _ in selected.values() if "true_baseline" in record)
    if manifest_path.is_file():
        overlay = database_for_run(run, base, digest(manifest_path))
        for path in proofs:
            if digest(overlay / path.name) != digest(path):
                raise ValueError(f"The run already uses different differential output evidence for {path.name}")
        return overlay
    fasm = run / "design.fasm"
    original = fasm.read_bytes()
    grid = Database(str(base), PART).grid()
    updated, tables = corrected_fasm(grid, original.decode(), selected)
    unmodified = run / "nextpnr.fasm"
    root = run / OVERLAY
    with TemporaryDirectory(prefix=".differential-", dir=run) as folder:
        staging = Path(folder) / OVERLAY
        staging.mkdir()
        updated_tables = {}
        for filename, assignments in tables.items():
            contents = (base / filename).read_text()
            names = {fields[0] for line in contents.splitlines() if (fields := line.split())}
            if names & assignments.keys():
                raise ValueError(f"The installed database already assigns corrected features in {filename}")
            updated_tables[filename] = contents + "\n" + "\n".join(sorted(assignments.values())) + "\n"
        populate_overlay(base, staging, updated_tables, {"overlay.json", PSEUDO_RECORD, TRUE_BASELINE_RECORD, *RECORDS})
        with unmodified.open("xb") as stream:
            stream.write(original)
        final = Path(folder) / "design.fasm"
        final.write_text(updated)
        intermediate = run / "differential.fasm"
        with intermediate.open("x") as stream:
            stream.write(updated)
        artifacts = {intermediate.name: digest(intermediate), unmodified.name: digest(unmodified), routed.name: digest(routed)}
        for path in proofs:
            model = staging / path.name
            model.write_bytes(path.read_bytes())
            artifacts[f"{OVERLAY}/{path.name}"] = digest(model)
        used = {bank: {"case": case, "definition": path.name} for bank, (path, _, case, _) in selected.items()}
        manifest = {"part": PART, "banks": used, "artifacts_sha256": artifacts,
                    "tables_sha256": {filename: digest(staging / filename) for filename in tables}}
        (staging / "overlay.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        staging.rename(root)
        final.replace(fasm)
    return root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("database", type=Path)
    parser.add_argument("definitions", type=Path)
    args = parser.parse_args()
    print(prepare(args.run.resolve(strict=True), args.database.resolve(strict=True), args.definitions))


if __name__ == "__main__":
    main()
