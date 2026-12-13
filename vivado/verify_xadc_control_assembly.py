#!/usr/bin/env python3
"""Compare routed XADC settings with native frames and verify both assemblers."""

import argparse
import csv
import json
from pathlib import Path
import subprocess
import sys

import fasm
from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import coordinate, position
from slicem_wide_ram import json_text, read_stream
from verify_xadc_control_profile import SITE, TILE
from verify_xadc_init_assembly import BANKS, PART, TABLE, digest, populate_overlay


EXTRA_FIELDS = {
    "presence": ("IN_USE", "controlled-xadc-presence-verified"),
    "dclk-inversion": ("ZINV_DCLK", "controlled-xadc-clock-inversion-verified"),
    "convstclk-inversion": ("ZINV_CONVSTCLK", "controlled-xadc-clock-inversion-verified"),
    "control-profile": ("CONTROL_ACTIVE", "controlled-xadc-input-profile-verified"),
}


def load_definitions(definitions):
    fields, hashes = {}, {}
    for bank, addresses in BANKS.items():
        path = definitions / f"basys3-xadc-init-{bank}-words.json"
        record = json.loads(path.read_text())
        names = {f"INIT_{address:02X}[{bit}]" for address in addresses for bit in range(16)}
        if record["part"] != PART or record["status"] != "controlled-xadc-init-verified" or record["field_positions"].keys() != names:
            raise ValueError(f"Unexpected XADC register definition {path}")
        fields.update({name: coordinate(coord) for name, coord in record["field_positions"].items()})
        hashes[path.name] = digest(path)
    records = {}
    for source, (name, status) in EXTRA_FIELDS.items():
        path = definitions / f"basys3-xadc-{source}.json"
        record = json.loads(path.read_text())
        if record["part"] != PART or record["status"] != status or record["feature"] != f"MONITOR_BOT.XADC.{name}":
            raise ValueError(f"Unexpected XADC control definition {path}")
        records[name] = record
        hashes[path.name] = digest(path)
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


def write_overlay(overlay, database, fields, records):
    grid = Database(database, PART).grid()
    tile = grid.gridinfo_at_tilename(TILE)
    if tile.sites.get(SITE) != "XADC":
        raise ValueError(f"Unexpected XADC site in {TILE}")
    window = tile.bits[BlockType.CLB_IO_CLK]
    lines = []
    for name, (frame, word, bit) in sorted(fields.items()):
        minor, offset = int(frame, 16) - window.base_address, word - window.offset
        if not 0 <= minor < window.frames or not 0 <= offset < window.words:
            raise ValueError(f"Unexpected position of the XADC field {name}")
        token = f"{minor:02d}_{32 * offset + bit}"
        if name in records and records[name]["feature_token"] != token:
            raise ValueError(f"The XADC field {name} disagrees with the recorded tile-relative assignment")
        lines.append(f"MONITOR_BOT.XADC.{name} {token}\n")
    overlay.mkdir()
    populate_overlay(database, overlay, {}, {TABLE})
    (overlay / TABLE).write_text("".join(lines))


def check_case(run, exports, native, native_hash, tool, part, codec, overlay, layout, fields):
    prefix = f"{TILE}.XADC."
    candidate, previous = (exports / f"{tool_variant}.fasm" for tool_variant in ("candidate", "prior"))
    full_fasm = candidate.read_text()
    activity = f"{prefix}CONTROL_ACTIVE\n"
    if (full_fasm.replace(activity, "") != previous.read_text()
            or digest(exports / "candidate.json") != digest(exports / "prior.json")
            or digest(native) != native_hash):
        raise ValueError(f"Unexpected routing, FASM or native reference in {exports}")
    expected = read_stream(tool, part, native) & set(fields.values())
    run.mkdir()
    filtered, ledger, frames, image = (run / name for name in ("design.fasm", "feature-ledger.tsv", "design.frames", "design.bit"))
    filtered.write_text("".join(f"{line}\n" for line in full_fasm.splitlines() if line.startswith(prefix)))
    assigned = set()
    with ledger.open("w") as stream:
        rows = csv.writer(stream, delimiter="\t", lineterminator="\n")
        rows.writerow(("feature", "index", "origin", "tile_type", "xray_status", "frame_bits"))
        for line in fasm.parse_fasm_filename(filtered):
            for setting in fasm.canonical_features(line.set_feature):
                name = setting.feature.removeprefix(prefix)
                index = setting.start or 0
                coord = fields[name if name in fields else f"{name}[{index}]"]
                if coord in assigned:
                    raise ValueError(f"Repeated XADC frame assignment at {position(coord)}")
                assigned.add(coord)
                rows.writerow((setting.feature, index, "nextpnr", "MONITOR_BOT", "bit_mapping", f"{position(coord)}=1"))
    with frames.open("wb") as dest, (run / "assembly.log").open("wb") as log:
        subprocess.run([tool / "bin/fasm2frames", "--part", PART, "--db-root", overlay, filtered],
                       stdout=dest, stderr=log, check=True)
    subprocess.run([tool / "bin/xc7frames2bit", "--part_file", part, "--part_name", PART,
                    "--frm_file", frames, "--output_file", image], stdout=subprocess.DEVNULL, check=True)
    if assigned != expected or read_stream(tool, part, image) != expected:
        raise ValueError(f"The complete scoped XADC settings differ from the native image in {exports}")
    payload, reference = run / "rust.bin", run / "reference.bin"
    subprocess.run([codec, "assemble-basys3", layout, ledger, payload], check=True)
    subprocess.run([codec, "payload", image, reference], check=True)
    if payload.read_bytes() != reference.read_bytes():
        raise ValueError(f"The Rust payload differs from the OpenXC7 payload in {exports}")
    return {"activity_bit": int(fields["CONTROL_ACTIVE"] in expected), "native_image_sha256": native_hash,
            "open_fasm_sha256": digest(candidate), "open_placements_and_routes_sha256": digest(exports / "candidate.json"),
            "project_payload_sha256": digest(payload), "scoped_fasm_sha256": digest(filtered)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "exports", "definitions", "discovery", "variants", "codec"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    fields, records, hashes = load_definitions(args.definitions)
    profile = records["CONTROL_ACTIVE"]
    database = args.openxc7 / "share/prjxray-db/artix7"
    args.run.mkdir(parents=True)
    overlay, layout = args.run / "artix7", args.run / "layout.txt"
    write_overlay(overlay, database, fields, records)
    part = database / PART / "part.yaml"
    export_layout = Path(__file__).resolve().parents[1] / "openxc7/export-part-layout.py"
    subprocess.run([sys.executable, export_layout, part, layout], check=True)
    native = {"base": (args.discovery / "base/reference.bit", profile["cases"]["DEN"]["base_sha256"])}
    for directory, cases in ((args.discovery, profile["cases"]), (args.variants, profile["static_and_mixed_cases"])):
        native.update({name: (directory / name / "reference.bit", case["bitstream_sha256"]) for name, case in cases.items()})
    results = {name: check_case(args.run / name, args.exports / name, image, image_hash,
                                args.openxc7, part, args.codec, overlay, layout, fields)
               for name, (image, image_hash) in native.items()}
    print(json_text({"part": PART, "status": "xadc-control-fasm-and-frames-verified", "positions_verified": len(fields),
                     "definitions_sha256": hashes, "segbits_sha256": digest(overlay / TABLE), "fixtures": results,
                     "verifier_sha256": digest(Path(__file__))}), end="")


if __name__ == "__main__":
    main()
