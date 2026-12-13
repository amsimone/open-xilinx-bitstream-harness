#!/usr/bin/env python3
"""Load measured Artix-7 differential receiver fields for a single open build."""

import argparse
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from prjxray_corrections import PART, digest, populate_overlay


OVERLAY = "differential-input-artix7"
MANIFEST = f"{OVERLAY}/overlay.json"
DEFINITION = "basys3-io-differential-input.json"
KINDS = ("LIOB33", "RIOB33")
FEATURES = ("DIFF.DQS_BIAS", "IOB_Y1.TMDS_33.IN_DIFF")
USES_CORRECTION = re.compile(
    r"^[LR]IOB33_X\d+Y\d+\.(?:DIFF\.DQS_BIAS|IOB_Y[01]\.TMDS_33\.IN_DIFF)\b", re.MULTILINE
)


def corrected_tables(base, definition):
    record = json.loads(definition.read_text())
    assignments = record["feature_assignments"]
    if (record["part"] != PART or record["status"] != "controlled-io-differential-input-verified"
            or record["part_yaml_sha256"] != digest(base / PART / "part.yaml")
            or set(assignments) != {f"{kind}.{feature}" for kind in KINDS for feature in FEATURES}):
        raise ValueError("Expected verified Artix-7 differential receiver assignments")
    tables = {}
    for kind in KINDS:
        name = f"segbits_{kind.lower()}.db"
        lines = (base / name).read_text().splitlines()
        fields = {line.split()[0]: line.split()[1:] for line in lines if line.strip()}
        for feature in FEATURES:
            key = f"{kind}.{feature}"
            values = assignments[key]
            if key in fields and set(fields[key]) != set(values):
                raise ValueError(f"Conflicting upstream assignments for {key}")
            if key not in fields:
                lines.append(" ".join((key, *values)))
        tables[name] = "\n".join(lines) + "\n"
    return tables


def database_for_run(run, base, expected):
    root = run / OVERLAY
    manifest = root / "overlay.json"
    if expected is None:
        if manifest.exists():
            raise ValueError("The open build metadata is missing its differential input overlay")
        return base
    if digest(manifest) != expected:
        raise ValueError("The saved differential input overlay differs from build metadata")
    record = json.loads(manifest.read_text())
    definition = root / DEFINITION
    if digest(definition) != record["definition_sha256"]:
        raise ValueError("The saved differential input definition changed")
    tables = corrected_tables(base, definition)
    if tables.keys() != record["tables_sha256"].keys():
        raise ValueError("The saved differential input table list differs")
    for name, content in tables.items():
        if (root / name).read_text() != content or digest(root / name) != record["tables_sha256"][name]:
            raise ValueError(f"The saved differential input table differs at {name}")
    return root


def prepare(run, base, definition):
    if not USES_CORRECTION.search((run / "design.fasm").read_text()):
        return base
    root = run / OVERLAY
    tables = corrected_tables(base, definition)
    with TemporaryDirectory(prefix=".differential-input-", dir=run) as directory:
        staging = Path(directory) / OVERLAY
        staging.mkdir()
        populate_overlay(base, staging, tables, {DEFINITION, "overlay.json"})
        (staging / DEFINITION).write_bytes(definition.read_bytes())
        record = {"definition_sha256": digest(staging / DEFINITION),
                  "tables_sha256": {name: digest(staging / name) for name in tables}}
        manifest = staging / "overlay.json"
        manifest.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
        try:
            staging.rename(root)
        except OSError:
            if not (root / manifest.name).is_file():
                raise
            return database_for_run(run, base, digest(manifest))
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
