#!/usr/bin/env python3
"""Encode the verified ZHOLD mode for the Basys 3 MMCM's BUFG feedback path."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from prjxray.db import Database
from prjxray.grid_types import BlockType

from prjxray_corrections import PART, digest, populate_overlay


OVERLAY = "mmcm-compensation-artix7"
MANIFEST = f"{OVERLAY}/overlay.json"
FASM = f"{OVERLAY}/compensation.fasm"
ADDED = "MMCME2_ADV.COMP.BUFG_ZHOLD"
REMOVED = ("MMCME2_ADV.COMP.Z_ZHOLD", "CMT_LR_LOWER_B_MMCM_CLKFBIN.CMT_L_LOWER_B_CLK_IN3_HCLK")
KIND = "CMT_TOP_L_LOWER_B"
TILE = f"{KIND}_X106Y9"
SITE = "MMCME2_ADV_X1Y0/MMCME2_ADV"
TABLE = f"segbits_{KIND.lower()}.db"
DEFINITION = "basys3-mmcm-buffered-compensation.json"


def buffered_zhold(path):
    module, = json.loads(path.read_text())["modules"].values()
    cells = module["cells"].values()
    for cell in cells:
        if (cell["type"] != "MMCME2_ADV_MMCME2_ADV" or cell["attributes"].get("NEXTPNR_BEL") != SITE
                or cell["parameters"].get("COMPENSATION") != "ZHOLD"):
            continue
        ports = cell["connections"]
        return any(buffer["type"] == "BUFGCTRL"
                   and buffer["connections"].get("O") == ports["CLKFBIN"]
                   and buffer["connections"].get("I0") == ports["CLKFBOUT"]
                   for buffer in cells)
    return False


def corrected_inputs(base, run, definition):
    record = json.loads(definition.read_text())
    external = record["whole_frame_changes"]["ex_holdout"]
    if (record["part"] != PART or record["status"] != "controlled-mmcm-compensation-verified"
            or record["part_yaml_sha256"] != digest(base / PART / "part.yaml")
            or len(external) != 6 or external != record["whole_frame_changes"]["bi_holdout"]
            or record["whole_frame_changes"]["zh_holdout"]):
        raise ValueError("Expected the verified Basys 3 buffered feedback compensation model")
    info = Database(str(base), PART).grid().gridinfo_at_tilename(TILE)
    window = info.bits[BlockType.CLB_IO_CLK]
    table = (base / TABLE).read_text()
    rows = {row.split()[0]: row.split()[1:] for row in table.splitlines() if row.strip()}
    settings = {}
    for suffix in REMOVED:
        for field in rows[f"{KIND}.{suffix}"]:
            clean = field.lstrip("!")
            settings[clean] = not field.startswith("!")
    for coordinate, value in external.items():
        frame, word, bit = coordinate.split("_")
        minor, offset = int(frame, 16) - window.base_address, int(word) - window.offset
        if not (0 <= minor < window.frames and 0 <= offset < window.words and 0 <= int(bit) < 32):
            raise ValueError(f"The compensation bit {coordinate} is outside {TILE}")
        field = f"{minor:02d}_{32 * offset + int(bit):02d}"
        if settings.get(field, False) != bool(value):
            raise ValueError(f"The existing compensation assignment differs from Vivado at {coordinate}")
        settings[field] = not value
    fields = [("" if value else "!") + field for field, value in sorted(settings.items())]
    assignment = f"{KIND}.{ADDED} {' '.join(fields)}"
    if f"{KIND}.{ADDED}" in rows:
        raise ValueError("The private compensation feature already exists in the input database")
    removed = {f"{TILE}.{suffix}" for suffix in REMOVED}
    source = (run / "design.fasm").read_text().splitlines()
    if not removed <= set(source):
        raise ValueError("The routed MMCM feedback differs from the measured HCLK path")
    output = [line for line in source if line not in removed] + [f"{TILE}.{ADDED}"]
    return f"{table.rstrip()}\n{assignment}\n", "\n".join(output) + "\n"


def metadata(root, run):
    return {"part": PART, "definition_sha256": digest(root / DEFINITION),
            "table_sha256": digest(root / TABLE), "compensation_fasm_sha256": digest(root / "compensation.fasm"),
            "source_fasm_sha256": digest(run / "design.fasm"), "routed_sha256": digest(run / "routed.json")}


def database_for_run(run, base, expected):
    root = run / OVERLAY
    manifest = run / MANIFEST
    if expected is None:
        if manifest.exists():
            raise ValueError("Missing MMCM compensation correction hash")
        return base
    table, fasm = corrected_inputs(base, run, root / DEFINITION)
    if (digest(manifest) != expected or json.loads(manifest.read_text()) != metadata(root, run)
            or (root / TABLE).read_text() != table or (run / FASM).read_text() != fasm
            or not buffered_zhold(run / "routed.json")):
        raise ValueError("The saved MMCM correction differs from the recorded routed build")
    return root


def prepare(run, base, definition):
    if not buffered_zhold(run / "routed.json"):
        return base
    manifest = run / MANIFEST
    if manifest.exists():
        if digest(manifest.parent / DEFINITION) != digest(definition):
            raise ValueError("The build already uses a different MMCM compensation model")
        return database_for_run(run, base, digest(manifest))
    table, fasm = corrected_inputs(base, run, definition)
    with TemporaryDirectory(prefix=".mmcm-compensation-", dir=run) as temporary:
        staging = Path(temporary) / OVERLAY
        staging.mkdir()
        populate_overlay(base, staging, {TABLE: table}, {DEFINITION, "overlay.json", "compensation.fasm"})
        (staging / DEFINITION).write_bytes(definition.read_bytes())
        (staging / "compensation.fasm").write_text(fasm)
        (staging / "overlay.json").write_text(json.dumps(metadata(staging, run), indent=2, sort_keys=True) + "\n")
        try:
            staging.rename(manifest.parent)
        except OSError:
            if not manifest.is_file():
                raise
            return database_for_run(run, base, digest(staging / "overlay.json"))
    return manifest.parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("database", type=Path)
    parser.add_argument("definition", type=Path)
    args = parser.parse_args()
    print(prepare(args.run.resolve(strict=True), args.database.resolve(strict=True), args.definition))


if __name__ == "__main__":
    main()
