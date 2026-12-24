#!/usr/bin/env python3
"""Check configuration_model.py against sweeps by sweep_configuration.tcl, for the part in XC7_PART.

calibrate compares every bitstream of existing sweep runs with the model. prepare draws random option combinations and
saves their predicted packets and frame positions for a second design. verify requires the complete packet list, the CRC
values when CRC is on, and the dedicated frame positions to match. Other frame changes are allowed only in I/O tiles, for
options that act on I/O pins, and account_set_positions.py must explain them.
"""

import argparse
import json
from pathlib import Path
import random
import re

from account_set_positions import account, tables
from configuration_model import design_registers, frame_changes, packets as predict
from configuration_packets import cases as listed_cases, packets as read_packets, payload
from field_supplement import add_columns, borrow, extend
from slicem_wide_ram import TOOL, digest, json_text, read_stream
from verify_icap_sites import provenance
from verify_upstream_update import database
import xc7target

HERE = Path(__file__).resolve().parent
SOURCES = ("configuration_model.py", "configuration_packets.py", "sweep_configuration.tcl")
ON_PINS = ("BITSTREAM.CONFIG.UNUSEDPIN", "BITSTREAM.CONFIG.EXTMASTERCCLK_EN", "BITSTREAM.CONFIG.PERSIST")
FLASH = ("BITSTREAM.CONFIG.BPI_SYNC_MODE", "BITSTREAM.CONFIG.SPI_32BIT_ADDR", "BITSTREAM.CONFIG.SPI_BUSWIDTH")
# Values that need a matching design or other options.
SKIP = {("BITSTREAM.CONFIG.PERSIST", "YES"), ("BITSTREAM.READBACK.ICAP_SELECT", "BOTTOM"), ("BITSTREAM.STARTUP.STARTUPCLK", "USERCLK"), ("BITSTREAM.GENERAL.PERFRAMECRC", "YES"),
        ("BITSTREAM.GENERAL.DEBUGBITSTREAM", "YES")}


COLUMNS = {"xc7a35t": 0x400900, "xc7a200": 0x400C00, "xc7z020": 0x401900}
TABLE = []
for index in range(256):
    for _ in range(8):
        index = index >> 1 ^ (0x82F63B78 if index & 1 else 0)
    TABLE.append(index)


def crc_values(data):
    """Recompute the value of every CRC register write: CRC-32C over data then register address, least significant bit first."""
    words, at = payload(data)
    at, crc, register, result = at + 1, 0, None, []
    while at < len(words):
        word = words[at]
        kind, operation = word >> 29, word >> 27 & 3
        at += 1
        if kind == 1:
            register, count = word >> 13 & 0x3fff, word & 0x7ff
        elif kind == 2:
            count = word & 0x7ffffff
        else:
            continue
        if operation != 2:
            continue
        for value in words[at:at + count]:
            if register == 0:
                result.append((f"{value:08x}", f"{crc:08x}"))
                crc = 0
            elif register == 4 and value == 7:
                crc = 0
            elif register not in (8,):
                for byte in value.to_bytes(4, "little"):
                    crc = crc >> 8 ^ TABLE[(crc ^ byte) & 0xff]
                for shift in range(5):
                    crc = crc >> 1 ^ (0x82F63B78 if (crc ^ register >> shift) & 1 else 0)
        at += count
    return result


def compare(path, base_bits, options, context):
    """Differences between one bitstream and the model."""
    data = path.read_bytes()
    real, problems = read_packets(data), []
    if options.get("BITSTREAM.GENERAL.CRC") == "ENABLE":
        checked = crc_values(data)
        if len(checked) != 2 or any(a != b for a, b in checked):
            problems.append(f"CRC {checked}")
        real = [["CMD", "00000007"] if packet[0] == "CRC" else packet for packet in real]
    want = predict(options, context["idcode"], context["icap"], options.get("CONFIG_MODE", ""), context["words"], context["design"])
    if real[0] != want[0] or real[1:] != want[1:]:
        problems += [f"packet {i}: {a} instead of {b}" for i, (a, b) in enumerate(zip(real, want)) if a != b][:4] or [f"{len(real)} packets instead of {len(want)}"]
    flips = {(int(f, 16), w, b) for f, w, b in read_stream(context["openxc7"], context["layout"], path) ^ base_bits}
    expected = frame_changes(options, context["column"])
    other = {spot for spot in flips - expected}
    if expected - flips:
        problems.append(f"missing frame changes {sorted(expected - flips)[:4]}")
    if other and not any(options.get(key) not in (None, "DISABLE", "NO", "PULLDOWN") for key in ON_PINS):
        problems.append(f"extra frame changes {sorted(other)[:4]}")
    return problems, len(expected), other


def draw(seed, options):
    generator = random.Random(f"configuration-{seed}")
    chosen, flash = {}, generator.choice(FLASH)
    for key in generator.sample(sorted(options), min(len(options), 16)):
        if key == "BITSTREAM.GENERAL.CRC" or key in FLASH and key != flash or key.startswith("CONFIG_") or key == "CFGBVS":
            continue
        if key.endswith(("USERID", "USR_ACCESS", "NEXT_CONFIG_ADDR")):
            chosen[key] = f"0x{generator.getrandbits(32 if not key.endswith('ADDR') else 29):08X}"
        elif key.endswith(("TIMER_CFG", "TIMER_USR")):
            if not any("TIMER" in k for k in chosen):
                chosen[key] = f"0x{generator.getrandbits(24):08X}"
        elif values := [v for v in options[key] if (key, v) not in SKIP]:
            chosen[key] = generator.choice(values)
    return chosen | {"BITSTREAM.GENERAL.CRC": "ENABLE" if seed % 2 else "DISABLE"}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("phase", choices=("calibrate", "prepare", "verify"))
    parser.add_argument("runs", type=Path, nargs="+")
    parser.add_argument("--options", type=Path, help="option listing for prepare, in the form read by configuration_packets.py")
    parser.add_argument("--repository", type=Path)
    parser.add_argument("--revision")
    parser.add_argument("--count", type=int, default=32)
    parser.add_argument("--first", type=int, default=0, help="first seed for prepare")
    parser.add_argument("--design", type=Path, help="folder with the choices.json of the design whose options are swept")
    parser.add_argument("--column", type=lambda v: int(v, 16), default=COLUMNS.get(xc7target.PART[:7]), help="first frame of the CFG_CENTER_MID tile")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    run = args.runs[0]
    design = design_registers(json.loads((args.design / "choices.json").read_text())) if args.design else {}
    if args.phase == "prepare":
        options = {}
        for _, settings in listed_cases(args.options.read_text()):
            for key, value in settings[:1]:
                options.setdefault(key, []).append(value)
        chosen = {"base": {}} | {f"mixed-{seed}": draw(seed, options) for seed in range(args.first, args.first + args.count)}
        run.mkdir()
        (run / "cases.tsv").write_text("".join("\t".join([name, *(f"{k}={v}" for k, v in s.items())]) + "\n" for name, s in chosen.items()))
        (run / "predictions.json").write_text(json_text({"part": xc7target.PART, "options": chosen, "design": design, "sources_sha256": {name: digest(HERE / name) for name in SOURCES},
            "packets": {name: predict(s, 0, 0, s.get("CONFIG_MODE", ""), 0, design) for name, s in chosen.items()}, "frames": {name: sorted(frame_changes(s, args.column)) for name, s in chosen.items()}}))
        return
    layout, failed, report, count = xc7target.part_yaml(args.openxc7), {}, {}, 0
    if args.phase == "verify":
        saved = json.loads((run / "predictions.json").read_text())
        if saved["sources_sha256"] != {name: digest(HERE / name) for name in SOURCES}:
            raise ValueError("The model changed after the predictions")
        design = saved["design"]
        family = xc7target.family()
        grid = json.loads(database(args.repository, args.revision, f"{xc7target.fabric(args.openxc7)}/tilegrid.json", family))
        kinds = {t["type"] for t in grid.values()} | {a["alias"]["type"] for t in grid.values() for a in t["bits"].values() if "alias" in a}
        rows = tables(args.repository, args.revision, kinds, family)
        if family != "artix7":
            borrow(rows, tables(args.repository, args.revision, kinds | {"MONITOR_BOT"}, "artix7"))
        add_columns(grid)
        extend(rows)
    for run in args.runs:
        files = {path.stem: path for path in run.glob("s*/*.bit")}
        base = read_packets(files["base"].read_bytes())
        last = [p for p in base if p[0] == "CTL0"][0][1]
        context = {"idcode": int([p for p in base if p[0] == "IDCODE"][0][1], 16), "words": int([p for p in base if p[0] == "FDRI" and len(p) > 1][0][1].split()[0]),
                   "icap": int(last, 16) & 0x40000000, "column": args.column, "design": design, "openxc7": args.openxc7, "layout": layout}
        base_bits = read_stream(args.openxc7, layout, files["base"])
        for line in (run / "cases.tsv").read_text().splitlines():
            name, *fields = line.split("\t")
            settings = dict(field.split("=", 1) for field in fields)
            if name not in files:
                report[name] = "not written by Vivado"
                continue
            if settings.get("BITSTREAM.GENERAL.COMPRESS") == "TRUE" or any(settings.get(key) == "YES" for key in ("BITSTREAM.GENERAL.PERFRAMECRC", "BITSTREAM.GENERAL.DEBUGBITSTREAM")):
                report[name] = "other stream format"
                continue
            problems, dedicated, other = compare(files[name], base_bits, settings, context)
            if args.phase == "verify" and other:
                _, residual, _ = account(read_stream(args.openxc7, layout, files[name]), grid, rows)
                # The database has no rows for the dedicated positions that the model predicts and compare() has checked.
                residual -= {(f, w * 32 + b) for f, w, b in frame_changes(settings, args.column)}
                if residual:
                    problems.append(f"unexplained frame positions {sorted((hex(f), b // 32, b % 32) for f, b in residual)[:6]}")
            count += 1
            if problems:
                failed[name] = problems
            report[name] = {"dedicated_frame_changes": dedicated, "io_frame_changes": len(other), "sha256": digest(files[name])}
    result = {**TOOL, "part": xc7target.PART, "status": "configuration-differs" if failed else "configuration-model-verified", "checked": count, "failed": failed, "cases": report}
    if args.phase == "verify":
        result |= {"scope": "Random combinations of Vivado bitstream options: complete packet lists, CRC values and dedicated frame positions. Vivado bitstreams only.", "options": saved["options"], "design": design,
                   "sources_sha256": saved["sources_sha256"], "predictions_sha256": digest(run / "predictions.json"), "configuration_column": f"{args.column:08x}", **provenance(args.openxc7, layout),
                   "not_covered": ["encryption, which the installed Vivado licence does not include", "per-frame CRC and debug streams", "I/O standards of persisted pins"]}
    print(json_text(result), end="")


if __name__ == "__main__":
    main()
