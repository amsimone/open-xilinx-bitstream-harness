#!/usr/bin/env python3
"""Summarize the board-target seed bitstreams into one compact JSON record.

Reads runs/targets/<board>/seed-fixture/{design.bit,vivado.log,drc.rpt} and
records hashes, the .bit header, the IDCODE written by the bitstream and the
Vivado result. The bitstreams themselves stay in the ignored runs/ tree.
"""
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGETS = [
    ("pynq-z2", "xc7z020clg400-1", "0x03727093"),
    ("adalm-pluto", "xc7z010clg225-1", "0x03722093"),
    ("red-pitaya-v1", "xc7z010clg400-1", "0x03722093"),
    ("nitefury", "xc7a200tfbg484-2", "0x03636093"),
    ("zcu104", "xczu7ev-ffvc1156-2-e", "0x04a5a093"),
    ("kria-260", "xck26-sfvc784-2LV-c", None),
    ("alibaba-as02mc04", "xcku3p-ffvb676-1-e", None),
    ("bcu1525", "xcvu9p-fsgd2104-2L-e", None),
    ("litefury", "xc7a100tfgg484-2L", "0x03631093"),
    ("arty-a7-35t", "xc7a35ticsg324-1L", "0x0362d093"),
    ("seeed-spartan-edge", "xc7s15ftgb196-1", "0x03620093"),
    ("ultra96", "xczu3eg-sbva484-1-e", None),
    ("ultra96-v2", "xczu3eg-sbva484-1-i", None),
    ("ebaz4205", "xc7z010clg400-1", "0x03722093"),
    ("arty-s7-50", "xc7s50csga324-1", "0x0362f093"),
    ("cmod-s7-25", "xc7s25csga225-1", None),
    ("spartan7-s100", "xc7s100fgga676-1", "0x037c7093"),
    ("cora-z7-07s", "xc7z007sclg400-1", None),
    ("zynq-7015", "xc7z015clg485-1", None),
    ("zynq-7030", "xc7z030sbg485-1", "0x0372c093"),
    ("zc706", "xc7z045ffg900-2", None),
    ("kintex7-k70t", "xc7k70tfbg484-1", "0x03647093"),
    ("kintex7-k160t", "xc7k160tffg676-2", "0x0364c093"),
    ("genesys2", "xc7k325tffg900-2", "0x03651093"),
    ("arty-a7-100t", "xc7a100tcsg324-1", "0x03631093"),
    ("zedboard", "xc7z020clg484-1", "0x03727093"),
    ("alchitry-au", "xc7a35tftg256-1", "0x0362d093"),
    ("zuboard-1cg", "xczu1cg-sbva484-1-e", None),
    ("zynqup-zu2cg", "xczu2cg-sbva484-1-e", None),
    ("kintexup-ku5p", "xcku5p-ffvb676-2-e", None),
]


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def bit_header(data):
    """Parse the Xilinx .bit header fields a-e and return them with the payload offset."""
    (n,) = struct.unpack(">H", data[0:2])
    pos = 2 + n
    pos += 2  # key count, always 1
    fields = {}
    while True:
        key = chr(data[pos])
        pos += 1
        if key == "e":
            (length,) = struct.unpack(">I", data[pos:pos + 4])
            pos += 4
            return fields, pos, length
        (length,) = struct.unpack(">H", data[pos:pos + 2])
        pos += 2
        fields[key] = data[pos:pos + length].rstrip(b"\0").decode()
        pos += length


def idcodes(payload):
    """Every IDCODE register write (type-1 write, register 0x0c, one word)."""
    found = []
    for m in re.finditer(re.escape(bytes.fromhex("30018001")), payload):
        if m.start() % 4 == 0:
            (value,) = struct.unpack(">I", payload[m.end():m.end() + 4])
            found.append(f"0x{value:08x}")
    return found


def main():
    out = {
        "fixture": "Board-independent seed fixture: STARTUP CFGMCLK to BUFG to an 8-bit DONT_TOUCH counter. No top-level ports, so no package pins are driven.",
        "sources_sha256": {
            name: sha256(ROOT / "vivado" / name)
            for name in ("target_seed_fixture.v", "target_seed_bitstreams.tcl", "summarize_target_seed_bitstreams.py")
        },
        "artifact_location": "runs/targets/<board>/seed-fixture/ (ignored)",
        "targets": {},
    }
    for board, part, expected in TARGETS:
        run = ROOT / "runs" / "targets" / board / "seed-fixture"
        bit = run / "design.bit"
        entry = {"part": part, "expected_idcode": expected}
        if not bit.exists():
            entry["status"] = "not built"
            out["targets"][board] = entry
            continue
        data = bit.read_bytes()
        header, start, length = bit_header(data)
        log = (run / "vivado.log").read_text(errors="replace")
        version = re.search(r"Vivado v(\S+) \(64-bit\)", log)
        drc = (run / "drc.rpt").read_text(errors="replace")
        drc_counts = re.search(r"Checks found: (\d+)", drc)
        ids = idcodes(data[start:start + length])
        entry.update({
            "status": "built",
            "vivado": version.group(1) if version else None,
            "bit_header": {"design": header.get("a"), "part": header.get("b"), "date": header.get("c"), "time": header.get("d")},
            "bit_bytes": len(data),
            "payload_bytes": length,
            "bit_sha256": sha256(bit),
            "logic_location_sha256": sha256(run / "design.ll") if (run / "design.ll").exists() else None,
            "idcodes_written": sorted(set(ids)),
            "idcode_matches_expected": (expected in ids) if expected else None,
            "routed_drc_checks": int(drc_counts.group(1)) if drc_counts else None,
        })
        out["targets"][board] = entry
    out["targets"]["bcu1525"]["status"] = (
        "not built: no xcvu9p device data in the local Vivado 2026.2 install, and VU9P needs a paid Vivado edition"
    )
    if out["targets"]["alibaba-as02mc04"]["status"] == "not built":
        out["targets"]["alibaba-as02mc04"]["status"] = (
            "not built: synth_design fails with 'Loading part failed'; the local kintexuplus device data lacks "
            "the family-level devint files and public/ directory that zynquplus has"
        )
    if out["targets"]["kintexup-ku5p"]["status"] == "not built":
        out["targets"]["kintexup-ku5p"]["status"] = (
            "not built: 'Loading part failed', the same incomplete kintexuplus device data as the KU3P"
        )
    json.dump(out, sys.stdout, indent=2)
    print()


if __name__ == "__main__":
    main()
