#!/usr/bin/env python3
"""Prepare and validate a per-build copy of corrected Project X-Ray mappings."""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import xc7target


PART = xc7target.PART
FEATURE = "SLICEM_X0.DOUTMUX.MC31"
OVERLAY = "prjxray-artix7"
MANIFEST = f"{OVERLAY}/overlay.json"
DEFINITION = "basys3-slicem-mc31-mux.json"
TILE_TYPES = ("CLBLM_L", "CLBLM_R")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def populate_overlay(base, staging, tables, reserved):
    for path in base.iterdir():
        if path.name in tables:
            (staging / path.name).write_text(tables[path.name])
        elif path.name not in reserved:
            (staging / path.name).symlink_to(path)


def corrected_tables(root, record):
    replacements = record["feature_corrections"]
    if (record["part"] != PART or record["status"] != "controlled-slicem-mc31-mux-verified"
            or replacements.keys() != {f"{kind}.{FEATURE}" for kind in TILE_TYPES}):
        raise ValueError("Expected the verified Basys 3 MC31 correction")
    by_file = defaultdict(dict)
    for feature, change in replacements.items():
        kind = feature.split(".", 1)[0]
        old, new = change["upstream_bits"], change["bits"]
        if len(old) != 5 or len(new) != 4 or set(old) - {"30_10"} != set(new) or "30_10" not in old:
            raise ValueError(f"Unexpected measured correction for {feature}")
        by_file[f"segbits_{kind.lower()}.db"][feature] = old, new
    tables = {}
    for name, corrections in by_file.items():
        result = []
        found = set()
        for line in (root / name).read_text().splitlines(keepends=True):
            fields = line.split()
            if not fields or fields[0] not in corrections:
                result.append(line)
                continue
            feature, *bits = fields
            old, new = corrections[feature]
            if feature in found or set(bits) not in (set(old), set(new)):
                raise ValueError(f"The installed Project X-Ray entry differs for {feature}")
            found.add(feature)
            result.append(" ".join((feature, *new)) + "\n")
        if found != corrections.keys():
            raise ValueError(f"An expected MC31 feature is absent from {name}")
        tables[name] = "".join(result)
    return tables


def database_for_run(run, base, expected):
    manifest = run / MANIFEST
    if expected is None:
        if manifest.exists():
            raise ValueError("The open build metadata is missing its Project X-Ray correction")
        return base
    if digest(manifest) != expected:
        raise ValueError("The saved Project X-Ray correction manifest differs from the build metadata")
    record = json.loads(manifest.read_text())
    root = run / OVERLAY
    definition = root / DEFINITION
    if digest(definition) != record["definition_sha256"] or digest(run / "design.fasm") != record["fasm_sha256"]:
        raise ValueError("The Project X-Ray correction inputs differ from the assembled build")
    tables = corrected_tables(base, json.loads(definition.read_text()))
    if tables.keys() != record["tables_sha256"].keys():
        raise ValueError("The corrected Project X-Ray table list differs")
    for name, corrected in tables.items():
        if (root / name).read_text() != corrected or digest(root / name) != record["tables_sha256"][name]:
            raise ValueError(f"The assembled Project X-Ray table differs for {name}")
    return root


def prepare(run, base, definition):
    fasm = run / "design.fasm"
    if FEATURE not in fasm.read_text():
        return base
    manifest = run / MANIFEST
    if manifest.exists():
        root = database_for_run(run, base, digest(manifest))
        if digest(root / DEFINITION) != digest(definition):
            raise ValueError("The run already uses a different Project X-Ray correction")
        return root
    contents = definition.read_bytes()
    tables = corrected_tables(base, json.loads(contents))
    root = run / OVERLAY
    with TemporaryDirectory(prefix=".xray-overlay-", dir=run) as directory:
        staging = Path(directory) / OVERLAY
        staging.mkdir()
        populate_overlay(base, staging, tables, {DEFINITION, "overlay.json"})
        (staging / DEFINITION).write_bytes(contents)
        record = {
            "part": PART, "definition_sha256": digest(staging / DEFINITION), "fasm_sha256": digest(fasm),
            "tables_sha256": {name: digest(staging / name) for name in tables},
        }
        (staging / "overlay.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
        try:
            staging.rename(root)
        except OSError:
            if not manifest.is_file():
                raise
            return database_for_run(run, base, digest(staging / "overlay.json"))
    return root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("database", type=Path)
    parser.add_argument("definition", type=Path)
    args = parser.parse_args()
    print(prepare(args.run.resolve(strict=True), args.database.resolve(strict=True), args.definition))


if __name__ == "__main__":
    main()
