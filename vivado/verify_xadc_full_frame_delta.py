#!/usr/bin/env python3
"""Verify only the measured XADC INIT changes in a complete open bitstream."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

from compare_fasm_replay import coordinate
from lut_bank import PART, digest
from slicem_wide_ram import json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_xadc_init_assembly import BANKS
from xadc_assembly import TILE, database_for_run
import xc7target


PREFIX = f"{TILE}.XADC.INIT_"
FEATURE = re.compile(rf"^{re.escape(PREFIX)}[0-9A-F]{{2}}\[15:0\]")


def audit(run):
    record = json.loads((run / "build-ledger.json").read_text())
    for name in ("design.bit", "design.fasm", "design.frames"):
        if record["artifacts_sha256"][name] != digest(run / name):
            raise ValueError(f"The complete open XADC build changed at {run / name}")
    frames = record["frame_audit"]
    if (record["build"]["part"] != PART or record["features"]["missing_mapping"]
            or frames["expected_set_bits_missing"] or frames["set_bits_without_direct_attribution"]):
        raise ValueError(f"The XADC build has incomplete frame evidence at {run}")
    return record


def native_delta(definitions):
    expected = {}
    evidence = {}
    for bank in BANKS:
        path = definitions / f"basys3-xadc-init-{bank}-words.json"
        record = json.loads(path.read_text())
        if record["part"] != PART or record["status"] != "controlled-xadc-init-verified":
            raise ValueError(f"Unexpected XADC native register evidence in {path}")
        delta = record["cases"]["heldout"]["changed_positions"]
        if expected.keys() & delta.keys():
            raise ValueError("The two measured XADC register banks overlap")
        expected.update(delta)
        evidence[path.name] = digest(path)
    return expected, evidence


def substitute_init(base, heldout, assembled, ledger):
    replacement = {match[0]: line for line in (heldout / "design.fasm").read_text().splitlines()
                   if (match := FEATURE.match(line))}
    original = (base / "design.fasm").read_text().splitlines()
    if len(replacement) != 32 or {match[0] for line in original if (match := FEATURE.match(line))} != replacement.keys():
        raise ValueError("Both complete XADC builds must export all 32 INIT words")
    assembled.write_text("\n".join(replacement[match[0]] if (match := FEATURE.match(line)) else line
                                   for line in original) + "\n")
    baseline_ledger = (base / "feature-ledger.tsv").read_text().splitlines()
    update = (heldout / "feature-ledger.tsv").read_text().splitlines()
    ledger.write_text("\n".join([*(line for line in baseline_ledger if not line.startswith(PREFIX)),
                                 *(line for line in update if line.startswith(PREFIX))]) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "base", "heldout", "definitions", "codec"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    base, heldout = args.base.resolve(strict=True), args.heldout.resolve(strict=True)
    baseline = audit(base)
    audit(heldout)
    expected, evidence = native_delta(args.definitions)
    database = xc7target.database(args.openxc7)
    overlay = database_for_run(base, base / "design.fasm", database, baseline["build"]["xadc_overlay"])
    run = args.run.resolve()
    run.mkdir(parents=True)
    assembled, ledger, frames, image = (run / name for name in ("design.fasm", "feature-ledger.tsv", "design.frames", "design.bit"))
    substitute_init(base, heldout, assembled, ledger)
    tool = args.openxc7 / "bin"
    part = database / PART / "part.yaml"
    with frames.open("wb") as output, (run / "assembly.log").open("wb") as log:
        subprocess.run([tool / "fasm2frames", "--part", PART, "--db-root", overlay, assembled],
                       stdout=output, stderr=log, check=True)
    subprocess.run([tool / "xc7frames2bit", "--part_file", part, "--part_name", PART,
                    "--frm_file", frames, "--output_file", image], stdout=subprocess.DEVNULL, check=True)
    initial, updated = (read_stream(args.openxc7, part, path) for path in (base / "design.bit", image))
    actual = to_absolute(changes(initial, updated))
    if actual != expected or not all(coordinate("00000919_050_13") in data for data in (initial, updated)):
        raise ValueError("The complete open frame difference disagrees with the measured XADC register changes")
    layout, payload, reference = (run / name for name in ("layout.txt", "rust.bin", "reference.bin"))
    export_layout = Path(__file__).resolve().parents[1] / "openxc7/export-part-layout.py"
    subprocess.run([sys.executable, export_layout, part, layout], check=True)
    subprocess.run([args.codec, "assemble-basys3", layout, ledger, payload], check=True)
    subprocess.run([args.codec, "payload", image, reference], check=True)
    if payload.read_bytes() != reference.read_bytes():
        raise ValueError("The full Rust payload differs from the OpenXC7 payload")
    print(json_text({"part": PART, "status": "full-open-xadc-init-delta-verified", "positions": len(actual),
                     "scope": "Complete open frames with only the XADC INIT FASM assignments changed",
                     "native_definitions_sha256": evidence, "complete_paired_frame_delta": actual,
                     "baseline_bitstream_sha256": digest(base / "design.bit"), "open_bitstream_sha256": digest(image),
                     "project_payload_sha256": digest(payload), "feature_ledger_sha256": digest(ledger),
                     "verifier_sha256": digest(Path(__file__))}), end="")


if __name__ == "__main__":
    main()
