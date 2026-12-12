#!/usr/bin/env python3
"""Encode measured DSP48E1 multiplier and FOUR12 mode fields missing from FASM."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from prjxray.db import Database

from prjxray_corrections import PART, digest, populate_overlay


OVERLAY = "dsp-arithmetic-artix7"
MANIFEST = f"{OVERLAY}/overlay.json"
MULTIPLIER_DISABLED = "USE_MULT_NONE"
SIMD_SHARED = "USE_SIMD_FOUR12_TWO24"


def database_for_run(run, base, expected):
    manifest = run / MANIFEST
    if expected is None:
        if manifest.exists():
            raise ValueError("Open build metadata is missing its DSP assembly correction")
        return base
    if digest(manifest) != expected:
        raise ValueError("The DSP assembly manifest differs from the open build metadata")
    record = json.loads(manifest.read_text())
    for filename, expected_hash in record["artifacts_sha256"].items():
        if digest(run / filename) != expected_hash:
            raise ValueError(f"DSP assembly input changed at {filename}")
    overlay = run / OVERLAY
    for filename, expected_hash in record["tables_sha256"].items():
        if digest(overlay / filename) != expected_hash:
            raise ValueError(f"DSP assembly assignment table changed at {filename}")
    return overlay


def rows_for_model(definition):
    result = {}
    for tile in ("DSP_L", "DSP_R"):
        entries = {}
        for half in (0, 1):
            fields = definition["templates"][f"{tile}.{half}"]["dynamic"]
            (field, value), = fields.items()
            if value != 0:
                raise ValueError(f"Unexpected multiplier setting in {tile} half {half}")
            frame, index = map(int, field.split("_"))
            entries[f"{tile}.DSP48.DSP_{half}.{MULTIPLIER_DISABLED}"] = f"{frame:02d}_{index:02d}"
        result[f"segbits_{tile.lower()}.db"] = entries
    return result


def corrections(grid, original, cells):
    occupied_sites = {cell["attributes"]["NEXTPNR_BEL"].split("/", 1)[0] for cell in cells}
    tiles = {}
    for tile in grid.tiles():
        if tile.startswith(("DSP_L_", "DSP_R_")):
            info = grid.gridinfo_at_tilename(tile)
            for site in info.sites.keys() & occupied_sites:
                tiles[site] = tile
    existing = {line.partition("#")[0].strip() for line in original.splitlines()}
    additions = set()
    for cell in cells:
        site = cell["attributes"]["NEXTPNR_BEL"].split("/", 1)[0]
        half = int(site.rsplit("Y", 1)[1]) % 2
        prefix = f"{tiles[site]}.DSP48.DSP_{half}"
        if cell["parameters"].get("USE_MULT") == "NONE":
            additions.add(f"{prefix}.{MULTIPLIER_DISABLED}")
        if cell["parameters"].get("USE_SIMD") == "FOUR12":
            if f"{prefix}.USE_SIMD_FOUR12" not in existing:
                raise ValueError(f"The routed DSP is missing its FOUR12 FASM field at {site}")
            additions.add(f"{prefix}.{SIMD_SHARED}")
    return sorted(additions - existing)


def prepare(run, base, definition_path):
    routed_path = run / "routed.json"
    module, = json.loads(routed_path.read_text())["modules"].values()
    cells = [cell for cell in module["cells"].values() if cell["type"] == "DSP48E1_DSP48E1"
             and (cell["parameters"].get("USE_MULT") == "NONE" or cell["parameters"].get("USE_SIMD") == "FOUR12")]
    if not cells:
        return base
    record = json.loads(definition_path.read_text())
    if (record["part"] != PART or record["status"] != "controlled-dsp-arithmetic-extracted"
            or record["part_yaml_sha256"] != digest(base / PART / "part.yaml")):
        raise ValueError("Expected the verified Basys 3 DSP arithmetic model")
    manifest_path = run / MANIFEST
    if manifest_path.is_file():
        overlay = database_for_run(run, base, digest(manifest_path))
        if digest(overlay / definition_path.name) != digest(definition_path):
            raise ValueError("The run already uses a different DSP arithmetic model")
        return overlay
    fasm = run / "design.fasm"
    original = fasm.read_bytes()
    additions = corrections(Database(str(base), PART).grid(), original.decode(), cells)
    tables = {}
    for filename, assignments in rows_for_model(record).items():
        contents = (base / filename).read_text()
        existing = {line.split(maxsplit=1)[0]: " ".join(line.split()[1:]) for line in contents.splitlines() if line.strip()}
        for label, field in assignments.items():
            if label in existing and existing[label] != field:
                raise ValueError(f"The installed Project X-Ray database disagrees about {label}")
        tables[filename] = contents + "\n" + "".join(f"{label} {field}\n" for label, field in assignments.items()
                                                      if label not in existing)
    with TemporaryDirectory(prefix=".dsp-arithmetic-", dir=run) as temporary:
        staging = Path(temporary) / OVERLAY
        staging.mkdir()
        populate_overlay(base, staging, tables, {"overlay.json", definition_path.name})
        (staging / definition_path.name).write_bytes(definition_path.read_bytes())
        saved = run / "pre-dsp.fasm"
        with saved.open("xb") as stream:
            stream.write(original)
        updated = Path(temporary) / "design.fasm"
        updated.write_text(original.decode().rstrip("\n") + "\n" + "".join(f"{feature}\n" for feature in additions))
        manifest = {
            "part": PART, "features_added": additions,
            "artifacts_sha256": {fasm.name: digest(updated), saved.name: digest(saved),
                                 routed_path.name: digest(routed_path),
                                 f"{OVERLAY}/{definition_path.name}": digest(staging / definition_path.name)},
            "tables_sha256": {name: digest(staging / name) for name in tables},
        }
        (staging / "overlay.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        staging.rename(run / OVERLAY)
        updated.replace(fasm)
    return run / OVERLAY


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("database", type=Path)
    parser.add_argument("definition", type=Path)
    args = parser.parse_args()
    print(prepare(args.run.resolve(strict=True), args.database.resolve(strict=True), args.definition))


if __name__ == "__main__":
    main()
