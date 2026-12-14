#!/usr/bin/env python3
"""Prepare FASM and a local database for the routed Basys 3 PHASER clock probe."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re

from prjxray.db import Database
from prjxray.grid_types import BlockType

from prjxray_corrections import PART, digest, populate_overlay


PROFILES = "basys3-phaser-reference-clock-absolute-profiles.json"
REFMUX = re.compile(r"CMT_TOP_L_UPPER_B_X106Y(31|83)\.CMT_FREQ_PHASER_REFMUX_([01])\.CMT_FREQ_BB_PREF_IN([0-3])")
PERF = re.compile(r"HCLK_CMT_L_X106Y(26|78)\.(HCLK_CMT_MUX_PHSR_PERFCLK[0-3]\.HCLK_CMT_PHASERIN_RCLK0)")


def route_profile(lines):
    selectors = [match.groups() for line in lines if (match := REFMUX.fullmatch(line))]
    if len(selectors) != 2:
        raise ValueError("Expected one frequency and one memory clock reference route")
    frequency, memory = sorted(selectors, key=lambda entry: entry[1])
    row, _, frequency_channel = frequency
    if (memory[0], frequency[1], memory[1]) != (row, "0", "1") or memory[2] == frequency_channel:
        raise ValueError("The frequency and memory reference routes must use distinct channels in one region")
    return int(row) - 31, int(frequency_channel), int(memory[2])


def replaced_lines(lines, offset, frequency, memory):
    lower = f"CMT_TOP_L_LOWER_T_X106Y{18 + offset}"
    upper = f"CMT_TOP_L_UPPER_B_X106Y{31 + offset}"
    mmcm = f"CMT_TOP_L_LOWER_B_X106Y{9 + offset}"
    replaced = set()
    for role, channel in enumerate((frequency, memory)):
        replaced.update((f"{lower}.MMCMOUT_CLK_FREQ_BB_REBUFOUT{channel}.MMCMOUT_CLK_FREQ_BB_REBUFIN{role}",
                         f"{lower}.MMCM_CLK_FREQBB_REBUFOUT{channel}.MMCMOUT_CLK_FREQ_BB_REBUFOUT{channel}",
                         f"{upper}.CMT_FREQ_PHASER_REFMUX_{role}.CMT_FREQ_BB_PREF_IN{channel}"))
        endpoint = "FREQREFCLK" if role == 0 else "MEMREFCLK"
        expected = (f"{mmcm}.MMCMOUT_CLK_FREQ_BB_{role}.CMT_LR_LOWER_B_MMCM_CLKOUT{role}",
                    f"{upper}.CMT_FREQ_BB_PREF_IN{channel}.PLL_CLK_FREQBB_REBUFOUT{channel}",
                    f"{lower}.CMT_PHASER_IN_CA_{endpoint}.CMT_PHASER_BOT_REFMUX_{role}")
        if not set(expected) <= lines:
            raise ValueError(f"Unexpected source or destination for the PHASER reference channel {channel}")
    if not replaced <= lines:
        raise ValueError("Missing intermediate PHASER reference switches")
    return replaced


def clock_fields(record, offset, frequency, memory):
    if record["part"] != PART or record["status"] != "controlled-phaser-reference-clock-absolute-profiles-verified":
        raise ValueError("Expected measured Basys 3 PHASER reference clock profiles")
    enabled = {"occupied": {frequency, memory}, "memory_selector": {memory},
               "frequency_index_bit": {bit for bit in (1, 2) if frequency & bit},
               "memory_index_bit": {bit for bit in (1, 2) if memory & bit}}
    fields = {}
    addend = 0 if offset else 0x400000
    for role, factors in record["normalized_role_positions"].items():
        for factor, positions in factors.items():
            for position in positions:
                address, word, bit = position.split("_")
                coordinate = int(address, 16) + addend, int(word), int(bit)
                fields[coordinate] = int(int(factor) in enabled[role])
    if len(fields) != 40:
        raise ValueError("Expected exactly 40 independently measured PHASER reference clock positions")
    return fields


def table_fields(database, offset, fields):
    tiles = (f"CMT_TOP_L_LOWER_B_X106Y{9 + offset}", f"HCLK_CMT_L_X106Y{26 + offset}",
             f"CMT_TOP_L_UPPER_T_X106Y{44 + offset}")
    grid = Database(str(database), PART).grid()
    owners = {tile: grid.gridinfo_at_tilename(tile) for tile in tiles}
    assignments = defaultdict(list)
    for (frame, word, bit), value in sorted(fields.items()):
        for tile, info in owners.items():
            window = info.bits[BlockType.CLB_IO_CLK]
            minor, relative = frame - window.base_address, word - window.offset
            if 0 <= minor < window.frames and 0 <= relative < window.words and 0 <= bit < 32:
                assignments[tile].append(f"{'' if value else '!'}{minor:02}_{32 * relative + bit:02}")
                break
        else:
            raise ValueError(f"PHASER field at {frame:08x}_{word:03d}_{bit:02d} has no clock-tile window")
    return assignments, {tile: info.tile_type for tile, info in owners.items()}


def prepare(fasm, database, definitions, output):
    lines = fasm.read_text().splitlines()
    selected = set(lines)
    offset, frequency, memory = route_profile(selected)
    replaced = replaced_lines(selected, offset, frequency, memory)
    profile_path = definitions / PROFILES
    fields = clock_fields(json.loads(profile_path.read_text()), offset, frequency, memory)
    assignments, types = table_fields(database, offset, fields)
    performance = [match.groups() for line in selected if (match := PERF.fullmatch(line))]
    if len(performance) != 1 or int(performance[0][0]) != 26 + offset:
        raise ValueError("Expected one matching performance route from PHASER source zero")
    performance_path = definitions / f"basys3-phaser-perfclk-{'upper-' if offset else ''}source0.json"
    performance_record = json.loads(performance_path.read_text())
    if performance_record["part"] != PART or performance_record["status"] != "controlled-phaser-performance-clock-verified":
        raise ValueError("Expected measured Basys 3 PHASER performance clock fields")
    feature = f"HCLK_CMT_L.{performance[0][1]}"
    profile_feature = f"PHASER_REFERENCE_CLOCK_PROFILE_F{frequency}_M{memory}"
    entries = {types[tile]: {f"{types[tile]}.{profile_feature}": tokens} for tile, tokens in assignments.items()}
    entries.setdefault("HCLK_CMT_L", {})[feature] = performance_record["source_features"][feature]
    tables = {}
    for kind, additions in entries.items():
        filename = f"segbits_{kind.lower()}.db"
        path = database / filename
        existing = path.read_text().splitlines() if path.exists() else []
        by_name = {row.split()[0]: set(row.split()[1:]) for row in existing if row.split()}
        for name, tokens in additions.items():
            if name not in by_name:
                existing.append(" ".join((name, *tokens)))
            elif by_name[name] != set(tokens):
                raise ValueError(f"Existing clock assignment differs for {name}")
        tables[filename] = "\n".join(existing) + "\n"

    output.mkdir()
    overlay = output / "artix7"
    overlay.mkdir()
    populate_overlay(database, overlay, tables, set())
    new_lines = [line for line in lines if line not in replaced]
    new_lines.extend(f"{tile}.{profile_feature}" for tile in assignments)
    result = output / "clock-probe.fasm"
    result.write_text("\n".join(new_lines) + "\n")
    metadata = {"part": PART, "input_fasm_sha256": digest(fasm), "output_fasm_sha256": digest(result),
                "definitions_sha256": {path.name: digest(path) for path in (profile_path, performance_path)},
                "clock_positions": {f"{frame:08x}_{word:03d}_{bit:02d}": value
                                    for (frame, word, bit), value in sorted(fields.items())}}
    (output / "clock-profile.json").write_text(json.dumps(metadata, indent=2, sort_keys=True) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("fasm", "database", "definitions", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    prepare(args.fasm, args.database.resolve(strict=True), args.definitions, args.output)


if __name__ == "__main__":
    main()
