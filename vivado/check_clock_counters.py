#!/usr/bin/env python3
"""Check the counter rows of MMCME2_ADV and PLLE2_ADV against the settings of generated timing designs (XC7_PART).

For every integer counter the high and low times, the edge, the delay, the phase tap and the bypass follow from the
divider, duty cycle and phase as in Xilinx XAPP888. A fractional CLKOUT0 or CLKFBOUT also uses the second register of
CLKOUT5 or CLKOUT6 for its falling edge. With --vivado, the lock and filter tables are compared too: their values depend on the
feedback multiplier and come from the clocking wizard of the installed Vivado.

With spread spectrum CLKOUT2 and CLKOUT3 divide the modulation period: the two add up to 2 * sqrt(x) and differ by at most 1, where x is
SS_MOD_PERIOD times the oscillator frequency, over 16 for the CENTER modes and over 8 for the DOWN modes. HIGH and LOW do not differ.
The feedback counter is then in its fractional form even for a whole multiplier.
"""

import argparse
from collections import Counter
import json
from math import sqrt
from pathlib import Path
import re

from account_set_positions import tables
from field_supplement import correct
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


def fractional(divide, phase=0.0):
    """Fields of a counter that divides by eighths, and those it keeps in the second register of another output."""
    whole, eighths = int(divide), int(divide * 8) % 8
    odd = whole % 2 * 8 + eighths
    turn = int((phase + 0.01) * divide * 8 / 360)
    own = {"HIGH_TIME": whole // 2 - (odd <= 8), "LOW_TIME": whole // 2 - (odd <= 9), "FRAC": eighths, "FRAC_EN": 1, "FRAC_WF_R": int(1 <= odd <= 8),
           "PHASE_MUX": turn % 8, "DELAY_TIME": turn // 8 % 64, "EDGE": whole % 2, "NO_COUNT": int(whole == 1)}
    return own, {"FRAC_WF_F": int(2 <= odd <= 9 or divide == 2.125), "PHASE_MUX_F": (whole % 2 * 4 + eighths // 2 + turn) % 8}


def tables_of(vivado):
    """Lock and filter values by primitive, multiplier and bandwidth from the functions that Vivado ships."""
    result = {}
    for primitive, name in (("MMCME2_ADV", "mmcm"), ("PLLE2_ADV", "pll")):
        text = (vivado / f"data/ip/xilinx/clk_wiz_v6_0/mmcm_pll_drp_func_7s_{name}.vh").read_text()
        lock, low, high = (re.findall(rf"{width}'b([01_]+)", re.search(rf"{variable} = \{{(.*?)\}};", text, re.S)[1])
                           for variable, width in (("lookup", 40), ("lookup_low", 10), ("lookup_high", 10)))
        if not len(lock) == len(low) == len(high) == 64:
            raise ValueError(f"Unexpected tables in the {name} functions")
        result[primitive] = [[int(value.replace("_", ""), 2) for value in table] for table in (lock, low, high)]
    return result


def expected(settings, pins, shipped=None):
    """Yields (counter name, fields) for the counters in use."""
    big = settings["primitive"].startswith("MMCM")
    turns = settings["CLKFBOUT_MULT_F" if big else "CLKFBOUT_MULT"]
    fraction = lambda value: isinstance(value, float) and value % 1
    spread = settings.get("SS_EN") == "TRUE"
    shift = settings.get("CLKFBOUT_PHASE", 0.0)
    yield "DIVCLK", counter(settings["DIVCLK_DIVIDE"])
    if fraction(turns) or spread:
        own, other = fractional(turns, shift)
        yield "CLKFBOUT", own
        yield "CLKOUT6_CLKOUT2_FRACTIONAL", other
    else:
        yield "CLKFBOUT", counter(int(turns), 0.5, shift)
    if shipped:
        lock, low, high = shipped[settings["primitive"]]
        yield "LKTABLE", {"": lock[int(turns) - 1]}
        yield "TABLE", {"": (low if settings.get("BANDWIDTH") == "LOW" else high)[int(turns) - 1] | 3 * spread}
    if spread:
        ratio = settings["SS_MOD_PERIOD"] * turns / settings["CLKIN1_PERIOD"] / settings["DIVCLK_DIVIDE"] / (8 if settings["SS_MODE"].startswith("DOWN") else 16)
        both = int(2 * sqrt(ratio) + 0.5)
        yield "CLKOUT2", counter(both // 2)
        yield "CLKOUT3", counter(both - both // 2)
    for n in range(7 if big else 6):
        divide = settings.get("CLKOUT0_DIVIDE_F" if big and n == 0 else f"CLKOUT{n}_DIVIDE", 1)
        # The second register of outputs 5 and 6 also holds fields of a fractional CLKOUT0 and CLKFBOUT.
        if f"CLKOUT{n}" in pins and fraction(divide):
            own, other = fractional(divide, settings.get(f"CLKOUT{n}_PHASE", 0.0))
            yield f"CLKOUT{n}", own
            yield "CLKOUT5_CLKOUT2_FRACTIONAL", other
        elif f"CLKOUT{n}" in pins:
            yield f"CLKOUT{n}", counter(int(divide), settings.get(f"CLKOUT{n}_DUTY_CYCLE", 0.5), settings.get(f"CLKOUT{n}_PHASE", 0.0))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("designs", type=Path, nargs="+")
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--vivado", type=Path, help="installation directory with data/ip")
    args = parser.parse_args()
    shipped = tables_of(args.vivado) if args.vivado else None
    family, layout = xc7target.family(), xc7target.part_yaml(args.openxc7)
    grid = json.loads(database(args.repository, args.revision, f"{xc7target.fabric(args.openxc7)}/tilegrid.json", family))
    rows = tables(args.repository, args.revision, {t["type"] for t in grid.values()}, family)
    correct(rows)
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
            for output, fields in expected(settings, {f"CLKOUT{n}" for n in range(7) if f".CLKOUT{n}(" in line}, shipped):
                for field, value in fields.items():
                    bits = {}
                    for row, (_, ones, _) in table.items():
                        head, _, index = row.rstrip("]").partition("[")
                        if index and (head == f"{settings['primitive']}.{output}" if not field else re.fullmatch(rf"{settings['primitive']}\.{output}_(\w+_)?{field}", head)) or head == f"{settings['primitive']}.{output}_{field}" or not index and field and re.fullmatch(rf"{settings['primitive']}\.{output}_(CLKOUT\d|DIVCLK)_{field}", head):
                            bits[int(index or 0)] = (base + ones[0][0], start + ones[0][1]) in have
                    if not bits:
                        continue
                    found = sum(on << index for index, on in bits.items())
                    compared[field or output] += 1
                    if found != value:
                        wrong.append(f"{name} {output} {field} {found} instead of {value}, divider {settings.get(output + '_DIVIDE', settings.get(output + '_DIVIDE_F'))} phase {settings.get(output + '_PHASE')} duty {settings.get(output + '_DUTY_CYCLE')}")
        report[folder.name] = {"compared": dict(compared), "wrong": wrong}
    print(json_text({"part": xc7target.PART, "designs": report}), end="")


if __name__ == "__main__":
    main()
