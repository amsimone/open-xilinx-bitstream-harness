#!/usr/bin/env python3
"""Recompute an accepted device ledger from the recorded artifact hashes."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import subprocess
import sys


def digest(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def resolve(paths, expected):
    """Find the requested digests without depending on generated directory names."""
    remaining = set(expected)
    found = {}
    for path in paths:
        if not remaining:
            break
        if not path.is_file():
            continue
        actual = digest(path)
        if actual in remaining:
            found[actual] = path
            remaining.remove(actual)
    if remaining:
        raise ValueError(f"Missing required artifacts with SHA-256 {', '.join(sorted(remaining))}")
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("artifacts", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    snapshot = json.loads(args.snapshot.read_text())
    builds = snapshot["builds"]
    references = snapshot["vivado_reference_bitstreams"]
    run_files = sorted(args.artifacts.rglob("*.bit"))
    open_runs = [path for path in run_files if path.name == "design.bit"
                 and (path.parent / "build-ledger.json").is_file()]
    build_paths = resolve(open_runs, (build["bitstream_sha256"] for build in builds))
    replay_evidence = [build["replay_feature_evidence_sha256"] for build in builds
                       if "replay_feature_evidence_sha256" in build]
    replay_paths = resolve(sorted(args.artifacts.rglob("replay-feature-evidence.tsv")), replay_evidence)
    audit_paths = resolve(sorted(args.artifacts.rglob("essential-bit-audit.json")),
                          snapshot["essential_audit_reports_sha256"].values())
    reference_paths = resolve(run_files, references)

    inventory = Path(__file__).with_name("inventory-device.py")
    command = [sys.executable, str(inventory), str(args.output), "--openxc7", str(args.openxc7)]
    for build in builds:
        directory = build_paths[build["bitstream_sha256"]].parent
        replay = build.get("replay_feature_evidence_sha256")
        if replay:
            command.extend(("--replay", directory, replay_paths[replay].parent))
        else:
            command.extend(("--build", directory))
    for flag, records in (("--controlled", snapshot["controlled_records_sha256"]),
                          ("--field-comparison", snapshot["field_comparisons_sha256"])):
        for name, expected in records.items():
            path = args.snapshot.parent / Path(name).name
            if digest(path) != expected:
                raise ValueError(f"Recorded input differs from its accepted digest at {path}")
            command.extend((flag, path))
    for path in audit_paths.values():
        command.extend(("--essential-audit", path.parent))
    for path in reference_paths.values():
        command.extend(("--vivado-reference", path))
    if view := snapshot.get("vivado_device_view"):
        paths = resolve(sorted(args.artifacts.rglob("vivado-sites.tsv")), [view["site_table_sha256"]])
        command.extend(("--vivado-sites", next(iter(paths.values())).parent))
    subprocess.run(command, check=True)
    rebuilt = json.loads((args.output / "device-coverage.json").read_text())
    for optional in ("observations", "int_routing_templates"):
        if optional not in snapshot:
            rebuilt.pop(optional, None)
    missing = object()
    differences = sorted(key for key in snapshot.keys() | rebuilt.keys()
                         if snapshot.get(key, missing) != rebuilt.get(key, missing))
    if differences:
        raise ValueError(f"Recomputed device coverage differs in {', '.join(differences)}")
    print(f"Recomputed all accepted device coverage fields in {args.output}")


if __name__ == "__main__":
    main()
