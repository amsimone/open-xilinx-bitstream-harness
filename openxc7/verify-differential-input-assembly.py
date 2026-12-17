#!/usr/bin/env python3
"""Prove the complete frame change of a differential receiver correction."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "vivado"))
from verify_io_differential_input import PART, serialize
from verify_lut_sweep import decode_bits
from verify_ram_reference import digest
import xc7target


def physical_routes(run):
    module, = json.loads((run / "routed.json").read_text())["modules"].values()
    cells = {name: (cell["type"], cell["attributes"].get("NEXTPNR_BEL"))
             for name, cell in module["cells"].items()}
    nets = {name: net["attributes"].get("ROUTING", "")
            for name, net in module["netnames"].items()}
    return cells, nets


def check_build(run, encoder, codec):
    ledger_path = run / "build-ledger.json"
    ledger = json.loads(ledger_path.read_text())
    bitstream = run / "design.bit"
    if (ledger["build"]["part"] != PART or ledger["artifacts_sha256"]["design.bit"] != digest(bitstream)
            or ledger["artifacts_sha256"]["routed.json"] != digest(run / "routed.json")):
        raise ValueError(f"Open build artifacts disagree in {run}")
    if encoder.parent.resolve() != run.resolve() or digest(encoder / "project.bin") != digest(encoder / "reference.bin"):
        raise ValueError(f"Independent encoder evidence failed in {encoder}")
    with TemporaryDirectory(prefix="xc7-differential-input-") as directory:
        payload = Path(directory) / "payload.bin"
        subprocess.run([codec, "payload", bitstream, payload], check=True, stdout=subprocess.DEVNULL)
        if digest(payload) != digest(encoder / "reference.bin"):
            raise ValueError(f"Independent encoder evidence belongs to a different open payload in {run}")
    return {"bitstream_sha256": digest(bitstream), "ledger_sha256": digest(ledger_path),
            "rust_payload_sha256": digest(encoder / "project.bin"),
            "routed_netlist_sha256": digest(run / "routed.json")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("corrected", type=Path)
    parser.add_argument("native_verification", type=Path)
    parser.add_argument("case")
    parser.add_argument("baseline_encoder", type=Path)
    parser.add_argument("corrected_encoder", type=Path)
    parser.add_argument("codec", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    native = json.loads(args.native_verification.read_text())
    if native["part"] != PART or native["status"] != "exact-decoded-frame-data-match":
        raise ValueError("Expected verified fixed-route reference evidence")
    if physical_routes(args.baseline) != physical_routes(args.corrected):
        raise ValueError("Placement or physical routing changed in the open builds")
    bitread = args.openxc7 / "bin/bitread"
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    baseline = decode_bits(bitread, part, args.baseline / "design.bit")
    corrected = decode_bits(bitread, part, args.corrected / "design.bit")
    delta = serialize({pos: int(pos in corrected) for pos in baseline ^ corrected})
    if delta != native["cases"][args.case]["signed_frame_delta"]:
        raise ValueError(f"Open signed frame delta differs from the reference: {delta}")
    record = {
        "baseline": check_build(args.baseline, args.baseline_encoder, args.codec),
        "corrected": check_build(args.corrected, args.corrected_encoder, args.codec),
        "native_case": args.case, "native_profile": native["profile"],
        "native_verification_sha256": digest(args.native_verification),
        "signed_frame_delta": delta, "status": "exact-decoded-frame-delta-match",
    }
    print(json.dumps(record, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
