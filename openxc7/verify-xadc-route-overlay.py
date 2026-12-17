#!/usr/bin/env python3
"""Measure the XADC routing gap after applying the verified monitor switches."""

import argparse
import json
from pathlib import Path
import re
import subprocess

from prjxray_corrections import PART, digest, populate_overlay
import xc7target


TABLE = "ppips_monitor_bot.db"
PREFIX = "MONITOR_BOT."
STATUSES = {"controlled-xadc-input-routes-verified", "controlled-xadc-output-routes-verified",
            "controlled-xadc-input-profile-verified"}
MISSING = re.compile(r"Segment DB MONITOR_BOT, key (MONITOR_BOT\.\S+) not found from line")


def assemble(run, toolchain, fasm, database, label):
    log = run / f"{label}-assembly.log"
    with (run / f"{label}.frames").open("wb") as frames, log.open("wb") as errors:
        result = subprocess.run([toolchain / "bin/fasm2frames", "--part", PART, "--db-root", database, fasm],
                                stdout=frames, stderr=errors)
    diagnostic = log.read_text()
    missing = set(MISSING.findall(diagnostic))
    lookup_failures = diagnostic.count(" not found from line ")
    if (result.returncode == 0) != (not missing) or lookup_failures != len(missing):
        raise ValueError(f"Unexpected assembly failure in {log}")
    return missing


def verify(run, toolchain, fasm, proofs):
    database = xc7target.database(toolchain)
    routes = set()
    for proof in proofs:
        record = json.loads(proof.read_text())
        names = record["no_direct_bits_in_scope"]
        if (record["part"] != PART or record["status"] not in STATUSES
                or not all(name.startswith(PREFIX) for name in names)):
            raise ValueError(f"Unexpected XADC routing evidence in {proof}")
        routes.update(names)
    run.mkdir(parents=True)
    overlay = run / "artix7"
    overlay.mkdir()
    populate_overlay(database, overlay, {}, {TABLE})
    stock = (database / TABLE).read_text().splitlines() if (database / TABLE).exists() else []
    known = {line.split()[0] for line in stock if line.strip()}
    (overlay / TABLE).write_text("\n".join([*stock, *(f"{route} always" for route in sorted(routes - known))]) + "\n")
    before = assemble(run, toolchain, fasm, database, "stock")
    after = assemble(run, toolchain, fasm, overlay, "verified")
    if after != before - routes:
        raise ValueError("The monitor assembly gap differs from the verified route overlay")
    return {
        "part": PART, "status": "scoped-xadc-routing-overlay-verified", "fasm_sha256": digest(fasm),
        "definitions_sha256": {proof.name: digest(proof) for proof in proofs},
        "overlay_table_sha256": digest(overlay / TABLE), "stock_missing": sorted(before),
        "resolved": sorted(before - after), "remaining": sorted(after),
        "verifier_sha256": digest(Path(__file__)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("fasm", type=Path)
    parser.add_argument("evidence", nargs="+", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    report = verify(args.run, args.openxc7, args.fasm, args.evidence)
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
