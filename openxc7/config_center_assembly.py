#!/usr/bin/env python3
"""Add the measured Basys 3 ICAP and Device DNA presence fields."""

import argparse
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from mmcm_fractional_power_fasm import enabled
from prjxray_corrections import PART, digest, populate_overlay


TILE = "CFG_CENTER_MID_X46Y32"
TILE_TYPE = "CFG_CENTER_MID"
TABLE = "segbits_cfg_center_mid.db"
OVERLAY = "config-center-artix7"
ASSEMBLED = f"{OVERLAY}/assembled.fasm"
MANIFEST = f"{OVERLAY}/overlay.json"
DEFINITION = "basys3-config-center.json"
PRIMITIVES = {
    "ICAP_ICAP": ("ICAP_X0Y0/ICAP", "ICAP.IN_USE"),
    "DNA_PORT_DNA_PORT": ("DNA_PORT_X0Y0/DNA_PORT", "DNA_PORT.IN_USE"),
}


def requested_features(run):
    module, = json.loads((run / "routed.json").read_text())["modules"].values()
    features = set()
    for cell in module["cells"].values():
        if cell["type"] in PRIMITIVES:
            bel, feature = PRIMITIVES[cell["type"]]
            if cell["attributes"].get("NEXTPNR_BEL") != bel or feature in features:
                raise ValueError(f"Unexpected placement of the Basys 3 {feature} primitive")
            features.add(feature)
    return features


def inputs(run, source, base, definition):
    features = requested_features(run)
    record = json.loads(definition.read_text())
    if (record["part"], record["tile"], record["status"]) != (PART, TILE, "controlled-config-center-verified"):
        raise ValueError("Expected the verified Basys 3 configuration center record")
    replacements = {}
    for feature in features:
        fields = record["source_fields"][feature]
        if len(set(fields)) != 3 or any(re.fullmatch(r"004009(1a|1b)_06[89]_\d\d", key) is None for key in fields):
            raise ValueError(f"Unexpected verified fields for {feature}")
        bits = []
        for field in fields:
            frame, word, bit = field.split("_")
            if not 0 <= int(bit) < 32:
                raise ValueError(f"Invalid bit coordinate in {definition}")
            bits.append(f"{int(frame, 16) - 0x00400900:02d}_{int(word) * 32 + int(bit)}")
        replacements[f"{TILE_TYPE}.{feature}"] = " ".join(bits)
    table = []
    for row in (base / TABLE).read_text().splitlines():
        fields = row.split(maxsplit=1)
        if not fields or fields[0] not in replacements:
            table.append(row)
    table += [f"{feature} {mapping}" for feature, mapping in sorted(replacements.items())]
    additions = {(f"{TILE}.{feature}", 0) for feature in features} - enabled(source)
    contents = source.read_text()
    if additions:
        contents = contents.rstrip("\n") + "\n" + "".join(f"{feature}\n" for feature, _ in sorted(additions))
    return {TABLE: "\n".join(table) + "\n"}, contents, additions


def metadata(root, run, source):
    return {"part": PART, "routed_sha256": digest(run / "routed.json"), "source_sha256": digest(source),
            "definition_sha256": digest(root / DEFINITION), "table_sha256": digest(root / TABLE),
            "assembled_sha256": digest(root / Path(ASSEMBLED).name)}


def database_for_run(run, source, base, expected):
    path = run / MANIFEST
    if expected is None:
        if path.exists():
            raise ValueError("Missing configuration center assembly hash")
        return base, None
    root = path.parent
    record = json.loads(path.read_text())
    if digest(path) != expected or record != metadata(root, run, source):
        raise ValueError("The recorded configuration center inputs changed")
    tables, fasm, additions = inputs(run, source, base, root / DEFINITION)
    if ((root / TABLE).read_text() != tables[TABLE] or (run / ASSEMBLED).read_text() != fasm):
        raise ValueError("The assembly differs from the verified configuration center fields")
    return root, additions


def prepare(run, source, base, definition):
    if not requested_features(run):
        return base
    manifest = run / MANIFEST
    if manifest.exists():
        root, _ = database_for_run(run, source, base, digest(manifest))
        if digest(definition) != digest(root / DEFINITION):
            raise ValueError("The build uses a different configuration center mapping")
        return root
    tables, fasm, _ = inputs(run, source, base, definition)
    with TemporaryDirectory(prefix=".config-center-", dir=run) as temporary:
        stage = Path(temporary) / OVERLAY
        stage.mkdir()
        reserved = {DEFINITION, Path(MANIFEST).name, Path(ASSEMBLED).name}
        populate_overlay(base, stage, tables, reserved)
        (stage / DEFINITION).write_bytes(definition.read_bytes())
        (stage / Path(ASSEMBLED).name).write_text(fasm)
        saved = stage / Path(MANIFEST).name
        saved.write_text(json.dumps(metadata(stage, run, source), indent=2, sort_keys=True) + "\n")
        try:
            stage.rename(manifest.parent)
        except OSError:
            if not manifest.is_file():
                raise
            database_for_run(run, source, base, digest(saved))
    return manifest.parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "source", "database", "definition"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(prepare(args.run.resolve(strict=True), args.source, args.database.resolve(strict=True), args.definition))


if __name__ == "__main__":
    main()
