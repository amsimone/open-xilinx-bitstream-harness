#!/usr/bin/env python3
"""Locate, predict and verify UltraScale+ LUT INIT positions from vivado/us_lut_probe.tcl runs.

  us_lut_positions.py locate <run>                       -> <run>/positions.json
  us_lut_positions.py predict <source run> <target run>  -> <target run>/prediction.json (needs only base)
  us_lut_positions.py verify <target run>                -> <target run>/verification.json

Offsets in the .bit file are converted to frame addresses with the register (AFF) bit that Vivado lists in
the base logic location file. ff.bit toggles that register's INIT, which calibrates the file offset of the
listed bit. Frames inside the FDRI block are consecutive, so a frame k positions after the register's frame
in the stream has address register frame + k when both lie in the same column (checked by |k| < 64).
Bits within a word are numbered from the least significant bit, as in the logic location file: its frame
offset is word * 32 + bit. Changes in words 45 and 46, the frame ECC, are reported separately.
"""
import hashlib
import json
import re
import struct
import sys
import time
from pathlib import Path

WORDS = 93
FRAME_BITS = WORDS * 32
# Words 45 and 46 of each UltraScale+ frame hold the frame ECC that Vivado recomputes (observed on ZCU104:
# register and LUT edits change only parts of those two words besides their own bits).
ECC_WORDS = (45, 46)
# CLB rows per UltraScale+ clock region; one frame covers one region row.
ROWS = 60
SYNC = bytes.fromhex("aa995566")


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def site_info(run):
    return dict(line.split("\t", 1) for line in (run / "site.tsv").read_text().splitlines())


def fdri_block(data):
    """(start byte, length in words) of the largest FDRI write after the sync word."""
    pos = data.index(SYNC) + 4
    best = (0, 0)
    reg = None
    while pos + 4 <= len(data):
        (h,) = struct.unpack(">I", data[pos:pos + 4])
        pos += 4
        kind = h >> 29
        if kind == 1:
            reg, count = (h >> 13) & 0x1F, h & 0x7FF
        elif kind == 2:
            count = h & 0x7FFFFFF
        else:
            continue
        if reg == 2 and count > best[1]:
            best = (pos, count)
        pos += 4 * count
    if best[1] % WORDS:
        raise ValueError(f"FDRI block of {best[1]} words is not a whole number of {WORDS}-word frames")
    return best


def changed_bits(a, b, start, words):
    """Bit offsets in the FDRI block (MSB of the first word is 0) where a and b differ."""
    out = []
    end = start + 4 * words
    xa, xb = int.from_bytes(a[start:end], "big"), int.from_bytes(b[start:end], "big")
    diff = xa ^ xb
    total = 32 * words
    while diff:
        low = diff & -diff
        out.append(total - low.bit_length())
        diff ^= low
    return sorted(out)


def split(bit):
    """(frame index in the FDRI block, word, LSB-numbered bit) of an MSB-first FDRI bit offset."""
    index, in_frame = divmod(bit, FRAME_BITS)
    return index, in_frame // 32, 31 - in_frame % 32


def anchor(run):
    """The register bit from the logic location file and the FDRI block geometry."""
    # The first register of the probe slice listed in base.ll; us_lut_probe.tcl toggles the same one.
    site = site_info(run)["site"]
    pattern = re.compile(rf"^Bit\s+(\d+)\s+0x([0-9a-fA-F]+)\s+(\d+)\s+(\S+)\s+\d+\s+Block={site}\s+Latch=([A-H]Q2?)\b")
    hits = [m for line in (run / "base.ll").read_text().splitlines() if (m := pattern.match(line))]
    if not hits:
        raise ValueError(f"base.ll lists no register in {site}")
    m = hits[0]
    latch = m.group(5)
    toggle = run / "ff-toggle.tsv"
    if toggle.exists():
        toggled = dict(line.split("\t", 1) for line in toggle.read_text().splitlines())["latch"]
        if toggled != latch:
            raise ValueError(f"ff.bit toggled {toggled}, the anchor is {latch}")
    base = (run / "base.bit").read_bytes()
    start, words = fdri_block(base)
    ll_offset, frame, frame_offset = int(m.group(1)), int(m.group(2), 16), int(m.group(3))
    return {"site": site, "latch": latch, "ll_offset": ll_offset, "frame": frame, "frame_offset": frame_offset,
            "slr": m.group(4), "fdri_start_byte": start, "fdri_words": words}


def locate(run):
    a = anchor(run)
    base = (run / "base.bit").read_bytes()
    start, words = a["fdri_start_byte"], a["fdri_words"]
    def data(bits):
        return [b for b in bits if split(b)[1] not in ECC_WORDS]

    ff_all = changed_bits(base, (run / "ff.bit").read_bytes(), start, words)
    ff = data(ff_all)
    if len(ff) != 1:
        raise ValueError(f"Register INIT toggle changed {len(ff)} non-ECC FDRI bits: {ff}")
    ff_index, ff_word, ff_bit = split(ff[0])
    if ff_word * 32 + ff_bit != a["frame_offset"]:
        raise ValueError(f"Register toggle is at word {ff_word} bit {ff_bit}, the logic location file says offset {a['frame_offset']}")
    raw = [changed_bits(base, (run / f"lut{k}.bit").read_bytes(), start, words) for k in range(7)]
    patterns = [data(bits) for bits in raw]
    ecc_changes = sorted({b for bits in raw for b in bits} - {b for bits in patterns for b in bits})
    signatures = {}
    for k, bits in enumerate(patterns):
        for bit in bits:
            signatures.setdefault(bit, 0)
            signatures[bit] |= 1 << k
    positions, other = {}, []
    for bit, signature in sorted(signatures.items()):
        index = signature & 0x3F
        if signature & 0x40 and index not in positions:
            positions[index] = bit
        else:
            other.append(bit)
    if sorted(positions) != list(range(64)):
        raise ValueError(f"Located {len(positions)} of 64 INIT bits")
    for k in range(6):
        if {positions[i] for i in range(64) if (i >> k) & 1} != set(patterns[k]):
            raise ValueError(f"Pattern {k} does not change exactly its INIT positions")

    def describe(bit):
        index, word, lsb = split(bit)
        delta = index - ff_index
        if abs(delta) >= 64:
            raise ValueError(f"Position {bit} is {delta} frames from the register frame")
        return {"frame_delta": delta, "frame_address": f"0x{a['frame'] + delta:08x}", "word": word, "bit": lsb}

    report = {
        "scope": "LUT INIT bit i of probe_lut (I<n> locked to A<n+1>) toggled post-route; FDRI bit offsets converted to frame addresses from the logic-location register anchor.",
        "site": site_info(run),
        "anchor": {**a, "ff_toggle_fdri_bit": ff[0], "ff_frame_index": ff_index,
                   "ff_toggle_ecc_bits": len(ff_all) - 1},
        "ecc_words": list(ECC_WORDS),
        "ecc_bits_changed_by_patterns": len(ecc_changes),
        "ecc_changes_outside_words": [b for b in ecc_changes if split(b)[1] not in ECC_WORDS],
        "init_positions": {f"INIT[{i}]": describe(positions[i]) for i in range(64)},
        "other_changed_positions": [describe(bit) for bit in other],
        "bitstreams_sha256": {name: sha256(run / name) for name in
                              ["base.bit", "ff.bit", *[f"lut{k}.bit" for k in range(7)]]},
        "logic_location_sha256": sha256(run / "base.ll"),
    }
    (run / "positions.json").write_text(json.dumps(report, indent=1) + "\n")
    return report


def predict(source, target):
    if any((target / f"lut{k}.bit").exists() for k in range(7)):
        raise SystemExit("Target already has pattern bitstreams; a prediction must come first")
    src = json.loads((source / "positions.json").read_text())
    a = anchor(target)
    target_site = site_info(target)
    y = [int(re.search(r"Y(\d+)$", site).group(1)) for site in (src["site"]["site"], target_site["site"])]
    if y[0] % ROWS != y[1] % ROWS:
        raise SystemExit(f"Source and target sites sit at different rows of their {ROWS}-row clock region")
    predicted = {}
    for name, p in src["init_positions"].items():
        minor = int(p["frame_address"], 16) & 0xFF
        predicted[name] = {"frame_address": f"0x{(a['frame'] & ~0xFF) | minor:08x}", "word": p["word"], "bit": p["bit"]}
    record = {
        "sealed_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "rule": ("Same tile type and row within the 60-row clock region: the target frame keeps the source's minor "
                 "address (bits 7:0) in the column of the target slice's register frame (bits 31:8), with the "
                 "source's word and bit."),
        "source_part": src["site"]["part"], "source_site": src["site"]["site"], "source_tile_type": src["site"]["tile_type"],
        "source_positions_sha256": sha256(source / "positions.json"),
        "target_site": target_site,
        "target_anchor": a,
        "predicted": predicted,
    }
    if record["source_tile_type"] != record["target_site"]["tile_type"]:
        raise SystemExit("Source and target tile types differ")
    path = target / "prediction.json"
    path.write_text(json.dumps(record, indent=1) + "\n")
    print(f"Sealed {path} sha256 {sha256(path)} at {record['sealed_utc']}")


def verify(target):
    prediction = json.loads((target / "prediction.json").read_text())
    observed = locate(target)["init_positions"]
    mismatches = {name: {"predicted": p, "observed": observed[name]} for name, p in prediction["predicted"].items()
                  if (p["frame_address"], p["word"], p["bit"]) !=
                  (observed[name]["frame_address"], observed[name]["word"], observed[name]["bit"])}
    result = {"prediction_sha256": sha256(target / "prediction.json"), "predicted": len(prediction["predicted"]),
              "matched": len(prediction["predicted"]) - len(mismatches), "mismatches": mismatches}
    (target / "verification.json").write_text(json.dumps(result, indent=1) + "\n")
    print(f"{result['matched']}/{result['predicted']} INIT positions match the sealed prediction")
    return result


if __name__ == "__main__":
    mode, *paths = sys.argv[1:]
    paths = [Path(p).resolve() for p in paths]
    if mode == "locate":
        r = locate(*paths)
        print(json.dumps({k: r["init_positions"][k] for k in ("INIT[0]", "INIT[63]")}), len(r["other_changed_positions"]), "other changed positions")
    elif mode == "predict":
        predict(*paths)
    elif mode == "verify":
        verify(*paths)
    else:
        raise SystemExit(__doc__)
