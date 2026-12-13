#!/usr/bin/env python3
"""Preserve the measured IDELAY pipeline type in the Project X-Ray assembler."""

import argparse
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from prjxray_corrections import PART, digest, populate_overlay


OVERLAY = "idelay-artix7"
MANIFEST = f"{OVERLAY}/overlay.json"
DEFINITION = "basys3-idelay-variable-modes.json"
TRANSFER = "basys3-idelay-variable-modes-transfer.json"
PIPE_ALIAS = "IDELAY_TYPE_VAR_LOAD_PIPE"
KINDS = {"LIOI3", "LIOI3_TBYTESRC", "RIOI3", "RIOI3_TBYTESRC"}
CHOICE = re.compile(rf"^([LR]IOI3(?:_TBYTESRC)?)_X\d+Y\d+\.IDELAY_Y[01]\.{PIPE_ALIAS}(?:\s|$)", re.MULTILINE)


def table_name(kind):
    return f"segbits_{kind.lower()}.db"


def corrected_table(original, aliases):
    rows = {}
    for line in original.splitlines():
        fields = line.split()
        if fields:
            rows.setdefault(fields[0], []).append(fields[1:])
    additions = []
    for alias, assignment in sorted(aliases.items()):
        source = alias.removesuffix("_PIPE")
        bits = assignment["signed_type_bits"]
        source_rows = rows.get(source, ())
        if assignment["equivalent_type_feature"] != source or len(source_rows) != 1 or set(source_rows[0]) != set(bits):
            raise ValueError(f"The Project X-Ray delay mode disagrees with the measurement for {source}")
        installed = rows.get(alias)
        if installed is None:
            additions.append(" ".join((alias, *bits)))
        elif len(installed) != 1 or set(installed[0]) != set(bits):
            raise ValueError(f"The installed IDELAY pipeline alias differs for {alias}")
    return original if not additions else original.rstrip("\n") + "\n" + "\n".join(additions) + "\n"


def corrected_tables(base, definition, fasm, transfer):
    requested = set(CHOICE.findall(fasm.read_text()))
    if not requested:
        raise ValueError("The build uses no IDELAY pipeline aliases")
    record = json.loads(definition.read_text())
    aliases = record["pipeline_type_aliases"]
    required = {f"LIOI3.IDELAY_Y{half}.{PIPE_ALIAS}" for half in range(2)}
    if (record["part"] != PART or record["status"] != "controlled-idelay-variable-modes-verified"
            or aliases.keys() != required):
        raise ValueError("Expected the measured Basys 3 IDELAY pipeline aliases")
    if requested - {"LIOI3"}:
        measured = json.loads(transfer.read_text())
        required = {f"{kind}.IDELAY_Y{half}.{PIPE_ALIAS}" for kind in KINDS for half in range(2)}
        if (measured["part"] != PART or measured["status"] != "controlled-idelay-variable-modes-transferred"
                or measured["basis_sha256"] != digest(definition) or measured["pipeline_type_aliases"].keys() != required
                or any(measured["pipeline_type_aliases"][feature] != fields for feature, fields in aliases.items())):
            raise ValueError("Expected verified IDELAY pipeline transfers for the other I/O tile types")
        aliases = measured["pipeline_type_aliases"]
    return {table_name(kind): corrected_table((base / table_name(kind)).read_text(),
                                             {key: value for key, value in aliases.items() if key.startswith(kind + ".")})
            for kind in sorted(requested)}


def manifest_data(root, fasm, tables):
    record = {"part": PART, "fasm_sha256": digest(fasm),
              "definition_sha256": digest(root / DEFINITION)}
    if tables.keys() == {table_name("LIOI3")}:
        record["table_sha256"] = digest(root / table_name("LIOI3"))
    else:
        record["transfer_sha256"] = digest(root / TRANSFER)
        record["tables_sha256"] = {name: digest(root / name) for name in tables}
    return record


def database_for_run(run, base, expected):
    root = run / OVERLAY
    manifest = run / MANIFEST
    if expected is None:
        if manifest.exists():
            raise ValueError("Missing IDELAY correction hash in the build metadata")
        return base
    record = json.loads(manifest.read_text())
    fasm = run / "design.fasm"
    tables = corrected_tables(base, root / DEFINITION, fasm, root / TRANSFER)
    if (digest(manifest) != expected or record != manifest_data(root, fasm, tables)
            or any((root / name).read_text() != contents for name, contents in tables.items())):
        raise ValueError("The saved IDELAY pipeline assembler inputs differ from the recorded build")
    return root


def prepare(run, base, definition):
    root = run / OVERLAY
    manifest = run / MANIFEST
    fasm = run / "design.fasm"
    transfer = definition.with_name(TRANSFER)
    tables = corrected_tables(base, definition, fasm, transfer)
    transferred = tables.keys() != {table_name("LIOI3")}
    if manifest.exists():
        if (digest(root / DEFINITION) != digest(definition)
                or transferred and digest(root / TRANSFER) != digest(transfer)):
            raise ValueError("The build already uses a different IDELAY correction definition")
        return database_for_run(run, base, digest(manifest))
    with TemporaryDirectory(prefix=".idelay-overlay-", dir=run) as temporary:
        staging = Path(temporary) / OVERLAY
        staging.mkdir()
        populate_overlay(base, staging, tables, {DEFINITION, TRANSFER, "overlay.json"})
        (staging / DEFINITION).write_bytes(definition.read_bytes())
        if transferred:
            (staging / TRANSFER).write_bytes(transfer.read_bytes())
        record = manifest_data(staging, fasm, tables)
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
