#!/usr/bin/env python3
"""Add verified Basys 3 XADC settings and fixed monitor routes to an open build."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from prjxray.db import Database
from prjxray.grid_types import BlockType

from part_layout import data_mask
from prjxray_corrections import PART, digest, populate_overlay


TILE = "MONITOR_BOT_X46Y79"
SITE = "XADC_X0Y0"
SEGBITS = "segbits_monitor_bot.db"
PPIPS = "ppips_monitor_bot.db"
OVERLAY = "xadc-artix7"
MANIFEST = f"{OVERLAY}/overlay.json"
BANKS = {"config": range(0x40, 0x50), "threshold": range(0x50, 0x60)}
ROUTE_STATUSES = {"controlled-xadc-input-routes-verified", "controlled-xadc-output-routes-verified",
                  "controlled-xadc-input-profile-verified"}
ROUTE_RECORDS = ("output-routes", "status-output-routes", "input-route-pilot", "static-input-bank",
                 "dclk-route", "control-profile", "convstclk-terminal")
EXTRA_FIELDS = {
    "presence": ("IN_USE", "controlled-xadc-presence-verified"),
    "dclk-inversion": ("ZINV_DCLK", "controlled-xadc-clock-inversion-verified"),
    "convstclk-inversion": ("ZINV_CONVSTCLK", "controlled-xadc-clock-inversion-verified"),
    "control-profile": ("CONTROL_ACTIVE", "controlled-xadc-input-profile-verified"),
}


def coordinate(text):
    frame, word, bit = text.split("_")
    return frame, int(word), int(bit)


def read_definition(path):
    contents = path.read_bytes()
    return json.loads(contents), sha256(contents).hexdigest()


def load_definitions(definitions):
    fields, hashes = {}, {}
    for bank, addresses in BANKS.items():
        path = definitions / f"basys3-xadc-init-{bank}-words.json"
        record, hashes[path.name] = read_definition(path)
        names = {f"INIT_{address:02X}[{bit}]" for address in addresses for bit in range(16)}
        if (record["part"] != PART or record["status"] != "controlled-xadc-init-verified"
                or record["field_positions"].keys() != names):
            raise ValueError(f"Unexpected XADC register definition {path}")
        fields.update({name: coordinate(coord) for name, coord in record["field_positions"].items()})
    records = {}
    for source, (name, status) in EXTRA_FIELDS.items():
        path = definitions / f"basys3-xadc-{source}.json"
        record, hashes[path.name] = read_definition(path)
        if record["part"] != PART or record["status"] != status or record["feature"] != f"MONITOR_BOT.XADC.{name}":
            raise ValueError(f"Unexpected XADC control definition {path}")
        records[name] = record
        if status == "controlled-xadc-clock-inversion-verified":
            (coord,) = record["signed_delta"]["inverted"]
        elif name == "IN_USE":
            coord = record["position"]
        else:
            coord = record["activity_position"]
        fields[name] = coordinate(coord)
    if len(set(fields.values())) != 516:
        raise ValueError("Overlapping XADC configuration fields")
    return fields, records, hashes


def setting_entries(database, fields, records):
    grid = Database(database, PART).grid()
    tile = grid.gridinfo_at_tilename(TILE)
    if tile.sites.get(SITE) != "XADC":
        raise ValueError(f"Unexpected XADC site in {TILE}")
    window = tile.bits[BlockType.CLB_IO_CLK]
    entries = {}
    for name, (frame, word, bit) in sorted(fields.items()):
        minor, offset = int(frame, 16) - window.base_address, word - window.offset
        if (not 0 <= minor < window.frames or not 0 <= offset < window.words
                or not 0 <= bit < 32 or not data_mask(word) & (1 << bit)):
            raise ValueError(f"Unexpected position of the XADC field {name}")
        token = f"{minor:02d}_{32 * offset + bit}"
        if name in records and records[name]["feature_token"] != token:
            raise ValueError(f"The XADC field {name} disagrees with the recorded tile-relative assignment")
        entries[f"MONITOR_BOT.XADC.{name}"] = token
    return entries


def merge_entries(path, added):
    stock = path.read_text().splitlines() if path.exists() else []
    missing = dict(added)
    for row in stock:
        fields = row.split()
        if fields and fields[0] in added:
            feature, *assignment = fields
            if missing.pop(feature, None) != " ".join(assignment):
                raise ValueError(f"The upstream XADC assignment differs for {feature}")
    return "\n".join([*stock, *(f"{name} {value}" for name, value in sorted(missing.items()))]) + "\n"


def tables_and_inputs(base, definitions):
    fields, records, hashes = load_definitions(definitions)
    settings = setting_entries(base, fields, records)
    routes = {}
    for name in ROUTE_RECORDS:
        path = definitions / f"basys3-xadc-{name}.json"
        record, recorded = read_definition(path)
        features = record["no_direct_bits_in_scope"]
        if (record["part"] != PART or record["status"] not in ROUTE_STATUSES
                or not all(feature.startswith("MONITOR_BOT.") for feature in features)):
            raise ValueError(f"Unexpected XADC routing evidence {path}")
        routes.update(dict.fromkeys(features, "always"))
        if path.name in hashes and hashes[path.name] != recorded:
            raise ValueError(f"The XADC definition {path} changed during assembly")
        hashes[path.name] = recorded
    return {SEGBITS: merge_entries(base / SEGBITS, settings), PPIPS: merge_entries(base / PPIPS, routes)}, hashes


def database_for_run(run, source, base, expected):
    manifest = run / MANIFEST
    if expected is None:
        if manifest.exists():
            raise ValueError("The build metadata is missing its XADC overlay")
        return base
    if digest(manifest) != expected:
        raise ValueError("The saved XADC overlay differs from the build metadata")
    root = manifest.parent
    record = json.loads(manifest.read_text())
    tables, definitions = tables_and_inputs(base, root / "definitions")
    if (record["part"] != PART or digest(source) != record["fasm_sha256"]
            or definitions != record["definitions_sha256"] or record["tables_sha256"].keys() != tables.keys()):
        raise ValueError("The XADC overlay inputs differ from the assembled build")
    for name, table in tables.items():
        if (root / name).read_text() != table or digest(root / name) != record["tables_sha256"][name]:
            raise ValueError(f"The assembled XADC table differs for {name}")
    return root


def prepare(run, source, base, definitions):
    manifest = run / MANIFEST
    tables, hashes = tables_and_inputs(base, definitions)
    if manifest.exists():
        root = database_for_run(run, source, base, digest(manifest))
        if any(digest(root / "definitions" / name) != expected for name, expected in hashes.items()):
            raise ValueError("The build uses different XADC definitions")
        return root
    root = run / OVERLAY
    with TemporaryDirectory(prefix=".xadc-overlay-", dir=run) as temporary:
        staging = Path(temporary) / OVERLAY
        staging.mkdir()
        populate_overlay(base, staging, tables, {"definitions", "overlay.json"})
        for name, table in tables.items():
            if not (staging / name).exists():
                (staging / name).write_text(table)
        inputs = staging / "definitions"
        inputs.mkdir()
        for name, expected in hashes.items():
            saved = inputs / name
            saved.write_bytes((definitions / name).read_bytes())
            if digest(saved) != expected:
                raise ValueError(f"The XADC definition {name} changed during assembly")
        record = {"part": PART, "fasm_sha256": digest(source), "definitions_sha256": hashes,
                  "tables_sha256": {name: digest(staging / name) for name in tables}}
        (staging / "overlay.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
        try:
            staging.rename(root)
        except OSError:
            if not manifest.is_file():
                raise
            return database_for_run(run, source, base, digest(staging / "overlay.json"))
    return root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "source", "database", "definitions"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(prepare(args.run.resolve(strict=True), args.source.resolve(strict=True),
                  args.database.resolve(strict=True), args.definitions.resolve(strict=True)))


if __name__ == "__main__":
    main()
