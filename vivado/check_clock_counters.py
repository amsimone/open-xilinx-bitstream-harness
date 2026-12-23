#!/usr/bin/env python3
"""Check the counter rows of MMCME2_ADV and PLLE2_ADV against the settings of generated timing designs (XC7_PART).

For every integer counter the high and low times, the edge, the delay, the phase tap and the bypass follow from the
divider, duty cycle and phase as in Xilinx XAPP888. Fractional counters are not covered here.
"""

import argparse
from collections import Counter
import json
from pathlib import Path

from account_set_positions import tables
from slicem_wide_ram import json_text, read_stream
from verify_upstream_update import database
import xc7target


def counter(divide, duty=0.5, phase=0.0):
    """Register fields of one integer counter. Times of 64 are stored as 0."""
    if divide == 1:
        high, low, edge = 1, 1, 0
    else:
        half = int(2 * divide * duty + 0.5)
        high, edge = half // 2, half % 2
        if high == 0:
            high, edge = 1, 0
        if high == divide:
            high, edge = divide - 1, 1
        low = divide - high
    eighths = int(phase / 360 * divide * 8 + 0.5)
    return {"HIGH_TIME": high % 64, "LOW_TIME": low % 64, "EDGE": edge, "NO_COUNT": int(divide == 1), "DELAY_TIME": eighths // 8 % 64, "PHASE_MUX": eighths % 8}


def expected(settings, pins):
    """Yields (counter name, fields) for the counters in use."""
    big = settings["primitive"].startswith("MMCM")
    turns = settings["CLKFBOUT_MULT_F" if big else "CLKFBOUT_MULT"]
    fraction = lambda value: isinstance(value, float) and value % 1
    yield "DIVCLK", counter(settings["DIVCLK_DIVIDE"])
    if not fraction(turns):
        yield "CLKFBOUT", counter(int(turns))
    for n in range(7 if big else 6):
        divide = settings["CLKOUT0_DIVIDE_F" if big and n == 0 else f"CLKOUT{n}_DIVIDE"]
        # The second register of outputs 5 and 6 also holds fields of a fractional CLKOUT0 and CLKFBOUT.
        if f"CLKOUT{n}" in pins and not fraction(divide):
            yield f"CLKOUT{n}", counter(int(divide), settings.get(f"CLKOUT{n}_DUTY_CYCLE", 0.5), settings.get(f"CLKOUT{n}_PHASE", 0.0))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("designs", type=Path, nargs="+")
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    family, layout = xc7target.family(), xc7target.part_yaml(args.openxc7)
    grid = json.loads(database(args.repository, args.revision, f"{xc7target.fabric(args.openxc7)}/tilegrid.json", family))
    rows = tables(args.repository, args.revision, {t["type"] for t in grid.values()}, family)
    tile_of, report = {site: name for name, tile in grid.items() for site in tile["sites"]}, {}
    for folder in args.designs:
        have = {(int(frame, 16), word * 32 + bit) for frame, word, bit in read_stream(args.openxc7, layout, folder / "reference.bit")}
        placed = {fields[0]: fields[2] for fields in (line.split("\t") for line in (folder / "reference-cells.tsv").read_text().splitlines())}
        source, compared, wrong = (folder / "probe.v").read_text().splitlines(), Counter(), []
        for name, settings in json.loads((folder / "choices.json").read_text()).items():
            if settings.get("primitive") not in ("MMCME2_ADV", "PLLE2_ADV"):
                continue
            line = next(text for text in source if f" {name} (" in text)
            tile = tile_of[placed[name]]
            area, table = grid[tile]["bits"]["CLB_IO_CLK"], {row[0].split(".", 1)[1]: row for row in rows[grid[tile]["type"]]["CLB_IO_CLK"]}
            base, start = int(area["baseaddr"], 16), area["offset"] * 32
            for output, fields in expected(settings, {f"CLKOUT{n}" for n in range(7) if f".CLKOUT{n}(" in line}):
                for field, value in fields.items():
                    bits = {}
                    for row, (_, ones, _) in table.items():
                        head, _, index = row.rstrip("]").partition("[")
                        if head.startswith(f"{settings['primitive']}.{output}_") and (head.endswith(field)) and index:
                            bits[int(index)] = (base + ones[0][0], start + ones[0][1]) in have
                    if not bits:
                        continue
                    found = sum(on << index for index, on in bits.items())
                    compared[field] += 1
                    if found != value:
                        wrong.append(f"{name} {output} {field} {found} instead of {value}, divider {settings.get(output + '_DIVIDE', settings.get(output + '_DIVIDE_F'))} phase {settings.get(output + '_PHASE')} duty {settings.get(output + '_DUTY_CYCLE')}")
        report[folder.name] = {"compared": dict(compared), "wrong": wrong}
    print(json_text({"part": xc7target.PART, "designs": report}), end="")


if __name__ == "__main__":
    main()
