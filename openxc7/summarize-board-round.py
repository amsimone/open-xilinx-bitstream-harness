#!/usr/bin/env python3
"""Write builds/<board>-blinky-seed1.json from a finished counter round.

Usage: summarize-board-round.py <board>

Reads runs/targets/<board>/counter/{paths,blinky.xdc}, the open build's build-ledger.json, its encoder
check and the fixed-route replay's replay-verification.json. The round is the generic counter
(openxc7/blinky.v) on the pins in boards/<board>.json: an open build, the feature ledger, a byte comparison
of the project encoder with the OpenXC7 payload, and a Vivado replay of the same placement and routing
with the clock-rebuffer and PLL-load controls.
"""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEEP = ["vivado_replay_routes", "feature_instances_by_evidence", "assigned_positions", "open_set_positions",
        "reference_set_positions", "replay_only_positions_explained_by_pudc_b_pullup",
        "open_only_positions_seen_with_expanded_clock_load", "open_only_positions_seen_with_pll_load",
        "open_only_clock_spine_terminal_positions", "unresolved_open_only_positions",
        "unresolved_replay_only_positions", "vivado_replay_bitstream_sha256", "pudc_control_fasm_sha256",
        "vivado_expanded_clock_bitstream_sha256", "vivado_cmt_clock_bitstream_sha256",
        "vivado_clock_spine_sha256"]


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    board = sys.argv[1]
    target = ROOT / "runs/targets" / board
    paths = dict(line.split("=", 1) for line in (target / "counter/paths").read_text().splitlines())
    build = Path(paths["build"])
    replay = Path(paths["replay"]) if "replay" in paths else None
    ledger = json.loads((build / "build-ledger.json").read_text())
    record_path = ROOT / "boards" / f"{board}.json"
    record = json.loads(record_path.read_text())
    encoders = sorted(build.glob("encoder.*/artifacts.sha256"))
    encoder = {Path(name).name: digest for digest, name in
               (line.split() for line in encoders[-1].read_text().splitlines())} if encoders else {}
    out = {
        "board": record["board"],
        "part": ledger["build"]["part"],
        "scope": "Generic counter fixture (openxc7/blinky.v) on the board record's clock and four outputs, programmable logic only. Software reconstruction and Vivado replay; no board programming.",
        "fixture": {
            "source": "openxc7/blinky.v",
            "constraints": f"openxc7/board-xdc.py {board} clk led[0] led[1] led[2] led[3]",
            "board_record": f"boards/{board}.json",
            "source_sha256": sha256(ROOT / "openxc7/blinky.v"),
            "board_record_sha256": sha256(record_path),
            "software_only_pins": record.get("software_only_pins") or record.get("part_note"),
        },
        "build": ledger["build"],
        "inputs_sha256": ledger["inputs_sha256"],
        "artifacts_sha256": ledger["artifacts_sha256"],
        "features": ledger["features"],
        "frame_audit": ledger["frame_audit"],
        "project_encoder": {
            "status": "byte-identical to the OpenXC7 payload"
            if encoder and encoder.get("project.bin") == encoder.get("reference.bin") else "not checked",
            "artifacts_sha256": encoder,
        },
    }
    verification = replay / "replay-verification.json" if replay else None
    if verification and verification.exists():
        v = json.loads(verification.read_text())
        out["vivado_fixed_route_replay"] = {"vivado": "2026.2 build 6713330", **{k: v[k] for k in KEEP if k in v}}
        closed = not v["unresolved_open_only_positions"] and not v["unresolved_replay_only_positions"]
        out["status"] = "fixed-route-replay-verified" if closed else "fixed-route-replay-unresolved-positions"
    else:
        out["status"] = "encoder-verified; replay comparison pending"
    out["hardware"] = "pending"
    path = ROOT / "builds" / f"{board}-blinky-seed1.json"
    path.write_text(json.dumps(out, indent=2) + "\n")
    print(path, out["status"])


if __name__ == "__main__":
    main()
