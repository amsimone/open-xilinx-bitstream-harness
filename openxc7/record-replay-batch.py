#!/usr/bin/env python3
"""Write one tracked record for a batch of accepted fixed-route CLB routing replays.

The specification lists each seed with its generator settings, the position ledger used to rank
rows, and the run directory that holds the build and the accepted replay. Each probe is
regenerated from the specification and must match the saved Verilog and placements byte for
byte, so the record is enough to recreate the experiment. The physical switch repairs and the
replay summaries are copied from the ignored run tree.
"""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import xc7target


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def artifacts(build):
    table = {}
    for line in (build / "artifacts.sha256").read_text().splitlines():
        value, name = line.split(maxsplit=1)
        if digest(build / name) != value:
            raise ValueError(f"{build / name} no longer matches artifacts.sha256")
        table[name] = value
    return table


def regenerate(root, python, row, seed_dir):
    options = ["--tile-type", "all", "--across-columns", "--per-group", row["per_group"], "--variant", row["variant"],
               "--row-offset", row["row_offset"], "--tap-offsets", *row["tap_offsets"].split(),
               "--control-taps", *row["control_taps"].split(), "--device-positions", str(root / row["ledger"])]
    if row["across_clock_regions"] == "yes":
        options.append("--across-clock-regions")
    with tempfile.TemporaryDirectory() as scratch:
        output = Path(scratch) / "probe"
        subprocess.run([python, root / "openxc7/generate-clb-routing-probe.py", output, *options], check=True,
                       capture_output=True, env={"PYTHONPATH": str(root / "openxc7")})
        for name in ("probe.v", "placements.tsv"):
            if (output / name).read_bytes() != (seed_dir / name).read_bytes():
                raise ValueError(f"Regenerating seed {row['seed']} did not reproduce {seed_dir / name}")
    return options


def repairs(replay):
    control = replay.parent
    edits = control / "edits.tsv"
    if replay.name != "evidence-replay" or not edits.exists():
        return {"switch_repairs": []}
    with edits.open() as table:
        rows = list(csv.DictReader(table, delimiter="\t"))
    return {"switch_repairs": rows, "repair_edits_sha256": digest(edits),
            "repaired_checkpoint_bitstream_sha256": digest(control / "updated.bit"),
            "physical_pip_verification_sha256": digest(replay / "physical-pip-verification.json")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("specification", type=Path)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--python", type=Path, default=Path.home() / "openxc7/venv/bin/python")
    args = parser.parse_args()
    root = args.root.resolve()
    with args.specification.open() as table:
        rows = list(csv.DictReader(table, delimiter="\t"))
    seeds, ledgers = [], {}
    for row in rows:
        work = root / row["work"]
        seed = row["seed"]
        build = Path((work / f"path-{seed}.txt").read_text().strip())
        replay = Path((work / f"accepted-replay-{seed}.txt").read_text().strip())
        options = regenerate(root, args.python, row, work / f"seed-{seed}")
        ledgers.setdefault(row["ledger"], digest(root / row["ledger"]))
        verification = json.loads((replay / "replay-verification.json").read_text())
        if (verification["build_seed"] != int(seed) or verification["unresolved_open_only_positions"]
                or verification["unresolved_replay_only_positions"]
                or verification["open_bitstream_sha256"] != digest(build / "design.bit")
                or set(verification["vivado_replay_routes"].values()) != {verification["vivado_replay_routes"]["routable nets"], 0}):
            raise ValueError(f"Seed {seed} does not have a clean accepted replay in {replay}")
        seeds.append({
            "seed": int(seed), "generator_options": options,
            "generated_sources_sha256": {name: digest(work / f"seed-{seed}" / name)
                                         for name in ("probe.v", "placements.tsv")},
            "build_artifacts_sha256": artifacts(build),
            "vivado_replay": {key: verification[key] for key in (
                "vivado_replay_bitstream_sha256", "replay_feature_evidence_sha256", "vivado_replay_routes",
                "feature_instances_by_evidence", "assigned_positions", "open_set_positions",
                "reference_set_positions", "replay_only_positions_explained_by_pudc_b_pullup",
                "open_only_clock_spine_terminal_positions")},
            "replay_verification_sha256": digest(replay / "replay-verification.json"),
            **repairs(replay)})
    record = {
        "part": xc7target.PART, "vivado": "2026.2", "vivado_build": "6713330",
        "status": "fixed-route-replay-verified", "hardware": "pending",
        "scope": ("Ranked 25-lane and smaller mixed CLB routing probes. Each build was replayed in Vivado with "
                  "fixed routes after any physically equivalent switch repairs listed here, and every replay "
                  "matched with zero unresolved open-only or Vivado-only frame positions"),
        "generator_script_sha256": digest(root / "openxc7/generate-clb-routing-probe.py"),
        "constraints": "openxc7/basys3-hardblocks.xdc",
        "constraints_sha256": digest(root / "openxc7/basys3-hardblocks.xdc"),
        "ranking_ledgers_sha256": ledgers,
        "specification_sha256": digest(args.specification),
        "seeds": seeds}
    print(json.dumps(record, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
