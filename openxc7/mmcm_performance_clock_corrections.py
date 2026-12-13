#!/usr/bin/env python3
"""Assemble the verified Basys 3 MMCM performance-clock switch choices."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from prjxray_corrections import PART, digest, populate_overlay


OVERLAY = "mmcm-performance-artix7"
MANIFEST = f"{OVERLAY}/overlay.json"
DEFINITIONS = ("basys3-mmcm-performance-clock-x1y0.json", "basys3-mmcm-performance-clock-x1y1.json",
               "basys3-mmcm-performance-clock-open-routes.json")
ADDITIONAL_DEFINITIONS = (
    "basys3-mmcm-performance-clock-matrix-x1y0.json", "basys3-mmcm-performance-clock-matrix-x1y1.json",
    "basys3-mmcm-performance-feedback-x1y0.json", "basys3-mmcm-performance-feedback-x1y1.json",
)
CMT = "CMT_TOP_L_LOWER_B"
HCLK = "HCLK_CMT_L"
SITES = {f"{CMT}_X106Y9": CMT, f"{HCLK}_X106Y26": HCLK, f"{CMT}_X106Y61": CMT, f"{HCLK}_X106Y78": HCLK}
CHOICE = re.compile(r"^([^\s.]+)\.(CMT_L_LOWER_B_CLK_PERF[0-3]\.\S+|HCLK_CMT_MUX_PHSR_PERFCLK[0-3]\.\S+)$",
                    re.MULTILINE)


def tables_for_build(database, definitions, fasm, names):
    measured = {}
    for filename in names:
        record = json.loads((definitions / filename).read_text())
        if record["part"] != PART or record["status"] != "controlled-mmcm-performance-clock-verified":
            raise ValueError(f"Expected verified Basys 3 performance-clock mappings in {filename}")
        for name, bits in record["source_features"].items():
            kind, selector = name.split(".", 1)
            if kind not in (CMT, HCLK):
                continue
            tile = record["tiles"][kind]
            if SITES.get(tile) != kind or not bits or any(re.fullmatch(r"!?\d+_\d+", bit) is None for bit in bits):
                raise ValueError(f"Invalid performance-clock definition for {name}")
            location = tile, selector
            if location in measured and set(measured[location]) != set(bits):
                raise ValueError(f"Conflicting performance-clock records for {tile}.{selector}")
            measured[location] = bits
    selected = defaultdict(dict)
    for tile, selector in CHOICE.findall(fasm.read_text()):
        bits = measured.get((tile, selector))
        if bits:
            kind = SITES[tile]
            selected[f"segbits_{kind.lower()}.db"][f"{kind}.{selector}"] = bits
    tables = {}
    for filename, replacements in selected.items():
        path = database / filename
        rows = path.read_text().splitlines()
        remaining = replacements.copy()
        for index, line in enumerate(rows):
            fields = line.split()
            if fields and fields[0] in replacements:
                name = fields[0]
                if name not in remaining:
                    raise ValueError(f"Duplicate installed performance-clock setting {name}")
                bits = remaining.pop(name)
                if set(fields[1:]) != set(bits):
                    rows[index] = " ".join((name, *bits))
        rows.extend(" ".join((name, *bits)) for name, bits in sorted(remaining.items()))
        tables[filename] = "\n".join(rows) + "\n"
    return tables


def manifest_data(root, fasm, tables, names):
    return {"part": PART, "fasm_sha256": digest(fasm), "verified_definitions": {name: digest(root / name) for name in names},
            "tables_sha256": {name: digest(root / name) for name in tables}}


def database_for_run(run, database, manifest_hash):
    manifest = run / MANIFEST
    if not manifest_hash:
        if manifest.exists():
            raise ValueError("Missing performance-clock mapping manifest hash in the build")
        return database
    root = run / OVERLAY
    fasm = run / "design.fasm"
    record = json.loads(manifest.read_text())
    names = set(record["verified_definitions"])
    if not set(DEFINITIONS) <= names <= set(DEFINITIONS + ADDITIONAL_DEFINITIONS):
        raise ValueError("Unrecognized performance-clock definitions in the build manifest")
    tables = tables_for_build(database, root, fasm, sorted(names))
    if (not tables or digest(manifest) != manifest_hash or record != manifest_data(root, fasm, tables, names)
            or any(contents != (root / name).read_text() for name, contents in tables.items())):
        raise ValueError("The recorded performance-clock assembler inputs changed")
    return root


def prepare(run, database, definitions):
    root = run / OVERLAY
    manifest = run / MANIFEST
    fasm = run / "design.fasm"
    if not any(tile in SITES for tile, _ in CHOICE.findall(fasm.read_text())):
        return database
    if manifest.exists():
        installed = database_for_run(run, database, digest(manifest))
        names = json.loads(manifest.read_text())["verified_definitions"]
        if any(digest(root / name) != digest(definitions / name) for name in names):
            raise ValueError("The build already uses different performance-clock definitions")
        return installed
    names = DEFINITIONS + tuple(name for name in ADDITIONAL_DEFINITIONS if (definitions / name).is_file())
    tables = tables_for_build(database, definitions, fasm, names)
    if not tables:
        return database
    with TemporaryDirectory(prefix=".performance-clock-", dir=run) as temporary:
        stage = Path(temporary) / OVERLAY
        stage.mkdir()
        populate_overlay(database, stage, tables, {*names, "overlay.json"})
        for name in names:
            (stage / name).write_bytes((definitions / name).read_bytes())
        metadata = stage / "overlay.json"
        metadata.write_text(json.dumps(manifest_data(stage, fasm, tables, names), indent=2, sort_keys=True) + "\n")
        try:
            stage.rename(root)
        except OSError:
            if not manifest.is_file():
                raise
            return database_for_run(run, database, digest(metadata))
    return root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "database", "definitions"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(prepare(args.run.resolve(strict=True), args.database.resolve(strict=True), args.definitions))


if __name__ == "__main__":
    main()
