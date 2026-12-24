#!/usr/bin/env python3
"""Fields of the UltraScale+ DSP48E2, block RAM and UltraRAM cells.

fit <grid.json> <layout.json> <database folder> <rows.json> <fields.json> <design folder> ...
check <grid.json> <layout.json> <database folder> <rows.json> <fields.json> <design folder> ...

The designs come from generate_block_design.py. fit finds which settings decide each position. It lists the
positions that several settings explain equally well: add designs until there are none. check predicts every position of
the block tiles from the settings alone and compares whole tiles, and the block RAM contents. It needs fields.json only, so
save its checksum before the bitstream of a test design is read.

Settings that do not reach the stored bits as written:
- The DREG and ADREG positions of a DSP show a register only if the multiplier is on and takes the pre-adder (AMULTSEL or BMULTSEL is AD).
- A pin with an inverter that is tied to 0 is stored as an inverted 1. The D and CARRYINSEL pins of a DSP have no inverter. They have one
  position for a 0 and mostly one for a 1.
- A block RAM with a port of 72 bits (36 for half a block) stores all four widths as half of that, sets SDP, takes DOB_REG and
  RSTREG_PRIORITY_B from port A, and always stores an inverted RSTREGB.
- AUTO_SLEEP_LATENCY is a number of four bits. AVG_CONS_INACTIVE_CYCLES is not stored.
- CASCADE_ORDER is stored as flags for a cell below, a cell above, and exactly one of them. An UltraRAM port in a cascade never sets USE_EXT_CE.
  A block RAM stores a path from the cell below as off if CASDIMUX, CASDOMUX or CASOREGIMUX selects it with a constant 0.
- INIT_A, INIT_B, SRVAL_A and SRVAL_B are stored in an order that depends on the read width of the port, see initial_values.
- Three positions of a CLB row are set if an interface tile next to it routes a block output. An UltraRAM has one on each
  side, with positions of its own. One position of a 36 Kb block is set
  if no row does and no block above it takes its outputs through the cascade.
"""

from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys

import numpy

from check_rows import Design, database, number
from frames import addresses_of
from solve_settings import settings_of, solve

PRIMITIVES = ("DSP48E2", "RAMB18E2", "RAMB36E2", "URAM288")  # URAM288_BASE counts as a URAM288 without a cascade
TILES = {"DSP": "DSP", "BRAM": "BRAM", "URAM_URAM_FT": "URAM", "URAM_URAM_DELAY_FT": "URAM"}
# Vivado's defaults of settings that a design may leave out.
DEFAULTS = {"URAM288": {"AUTO_SLEEP_LATENCY": "8", "EN_AUTO_SLEEP_MODE": "FALSE"} | {f"BWE_MODE_{side}": "PARITY_INTERLEAVED" for side in "AB"} | {f"RST_MODE_{side}": "SYNC" for side in "AB"}
            | {f"{name}_{side}": "FALSE" for name in ("EN_ECC_RD", "EN_ECC_WR", "IREG_PRE", "OREG", "OREG_ECC", "USE_EXT_CE", "REG_CAS") for side in "AB"} | {f"CASCADE_ORDER_{side}": "NONE" for side in "AB"}
            | {f"SELF_{name}_{side}[{i}]": int(name == "MASK") for name in ("ADDR", "MASK") for side in "AB" for i in range(11)},
            "DSP48E2": {"USE_MULT": "MULTIPLY", "USE_SIMD": "ONE48", "PREADDINSEL": "A", "USE_WIDEXOR": "FALSE", "AMULTSEL": "A", "BMULTSEL": "B", "A_INPUT": "DIRECT", "B_INPUT": "DIRECT"},
            "RAM": dict.fromkeys(("EN_ECC_READ", "EN_ECC_WRITE", "EN_ECC_PIPE", "ENADDRENA", "ENADDRENB", "RDADDRCHANGEA", "RDADDRCHANGEB"), "FALSE") | {f"CASCADE_ORDER_{side}": "NONE" for side in "AB"}}
INVERTED = {"DSP48E2": {"ALUMODE": 4, "OPMODE": 9, "INMODE": 5} | dict.fromkeys(("CLK", "CARRYIN", *(f"RST{name}" for name in ("A", "B", "C", "D", "M", "P", "INMODE", "CTRL", "ALUMODE", "ALLCARRYIN"))), 1),
            "URAM288": dict.fromkeys(("CLK", *(f"{name}_{side}" for name in ("EN", "RDB_WR", "RST") for side in "AB")), 1),
            "RAM": dict.fromkeys(("CLKARDCLK", "CLKBWRCLK", "ENARDEN", "ENBWREN", "RSTRAMARSTRAM", "RSTRAMB", "RSTREGARSTREG", "RSTREGB"), 1)}
for kind, widths in INVERTED.items():
    DEFAULTS[kind] |= {f"IS_{pin}_INVERTED" + (f"[{i}]" if width > 1 else ""): 0 for pin, width in widths.items() for i in range(width)}
VALUES = re.compile(r"(INIT|SRVAL)_[AB]\[")
OUTPUTS = (((1, 21), (2, 27), (3, 24)), ((6, 21), (7, 27), (8, 24)))  # in each CLB row, for the first and the second interface tile
HEIGHT = {"DSP48E2": 240, "RAMB18E2": 240, "RAMB36E2": 240, "URAM288": 720}


def derive(settings, primitive, pins={}):
    """The settings as the block stores them, without the initial values. pins has the constant of every pin without a signal."""
    settings = DEFAULTS.get(primitive, DEFAULTS["RAM"]) | settings
    result = {key: value for key, value in settings.items() if not VALUES.match(key)}
    for name in result:
        if (match := re.fullmatch(r"IS_(\w+)_INVERTED(\[\d+\])?", name)) and pins.get(match[1] + (match[2] or "")) == "0":
            result[name] = 1 - result[name]
    for pin in ("CLK", "CLKARDCLK", "CLKBWRCLK"):
        if f"IS_{pin}_INVERTED" in result:
            result[f"pin {pin}"] = pins.get(pin, "signal")
    if primitive == "DSP48E2":
        result |= {f"pin {pin}[{i}]": pins.get(f"{pin}[{i}]", "signal") for pin, width in (("D", 27), ("CARRYINSEL", 3)) for i in range(width)}
        adder = settings["USE_MULT"] != "NONE" and "AD" in (settings["AMULTSEL"], settings["BMULTSEL"])
        for name in ("DREG", "ADREG"):
            result[name] = str(int(adder and settings[name] == "1")) if name in settings else None
        return result
    for side in "AB":
        # A cascade is stored as two flags: a cell below (LAST and MIDDLE) and a cell above (FIRST and MIDDLE).
        order = result.pop(f"CASCADE_ORDER_{side}")
        result |= {f"BELOW_{side}": str(int(order in ("LAST", "MIDDLE"))), f"ABOVE_{side}": str(int(order in ("FIRST", "MIDDLE")))}
        if primitive == "URAM288" and order != "NONE":
            result[f"USE_EXT_CE_{side}"] = "FALSE"
    if primitive == "URAM288":
        latency = int(result.pop("AUTO_SLEEP_LATENCY"))
        result.pop("AVG_CONS_INACTIVE_CYCLES", None)
        return result | {f"AUTO_SLEEP_LATENCY[{i}]": latency >> i & 1 for i in range(4)}
    whole = "36" if primitive == "RAMB18E2" else "72"
    for side in "AB":
        # A block RAM stores which paths from the cell below it can use. A path is off if its select pin is tied to 0.
        below = result.pop(f"BELOW_{side}") == "1"
        for path, pin in (("INPUT", "CASDIMUX"), ("OUTPUT", "CASDOMUX"), ("REGISTER", "CASOREGIMUX")):
            result[f"{path}_FROM_BELOW_{side}"] = str(int(below and pins.get(pin + side) != "0" and (path != "REGISTER" or str(settings[f"DO{side}_REG"]) == "1")))
    simple = whole in (settings["READ_WIDTH_A"], settings["WRITE_WIDTH_B"])
    result["SDP"] = str(int(simple))
    if simple:
        result |= {f"{port}_WIDTH_{side}": str(int(whole) // 2) for port in ("READ", "WRITE") for side in "AB"}
        result |= {"DOB_REG": result["DOA_REG"], "RSTREG_PRIORITY_B": result["RSTREG_PRIORITY_A"], "IS_RSTREGB_INVERTED": 1}
    return result


def order_of(settings, primitive, side):
    """The width class that decides the order of the initial values of a port."""
    return derive(settings, primitive)[f"READ_WIDTH_{side}"]


def cells_of(folder, primitive):
    return settings_of(folder, primitive) | (settings_of(folder, "URAM288_BASE") if primitive == "URAM288" else {})


def pins_of(folder):
    """{cell: {input pin: 0 or 1}} for the pins without a signal, from build_design.tcl. Vivado ties open pins itself."""
    result = defaultdict(dict)
    for line in (folder / "blockpins.tsv").read_text().splitlines():
        cell, pin, value = line.split("\t")
        result[cell][pin] = value
    return result


def samples_of(design, primitive, grid):
    pins = pins_of(design.folder)
    for name, (site, tile, settings) in cells_of(design.folder, primitive).items():
        yield tile, place_of(primitive, site), settings, pins[name]


def place_of(primitive, site):
    """Which of the sites of its kind in the tile this is, from the bottom."""
    row = int(site.split("Y")[1])
    return {"RAMB36E2": 0, "URAM288": row % 4}.get(primitive, row % 2)


def value_positions(rows, primitive, place, name):
    halves = ["LU"[place]] if primitive == "RAMB18E2" else ["L", "U"]
    return [rows[f"RAMB18E2_{half}.{name}[{i}]"][0][:2] for half in halves for i in range(18)]


def marks_of(design, grid, at_place):
    """{tile: names of the "in use" marks that apply}: 0 and 1 for the halves, any, 36 for a whole block RAM, and quiet for one whose outputs go nowhere, neither to the routing nor to a cascade."""
    result = defaultdict(set)
    for primitive in PRIMITIVES:
        for tile, place, settings, _ in samples_of(design, primitive, grid):
            if primitive != "RAMB36E2":
                result[tile] |= {str(place), "any"}
                continue
            busy = any(map(any, routed_rows(design, grid, tile, at_place))) or any(settings.get(f"CASCADE_ORDER_{side}") in ("FIRST", "MIDDLE") for side in "AB")
            result[tile] |= {"0", "1", "any", "36"} | (set() if busy else {"quiet"})
    return result


def routed_rows(design, grid, tile, at_place):
    """For each interface tile of a block tile, from the left, and each CLB row, whether it routes a block output."""
    first = int(re.search(r"Y(\d+)$", tile)[1])
    near = at_place[grid[tile]["type"], grid[tile]["grid_x"]]
    return [[any(".LOGIC_OUTS" in pip for pip in design.pips.get(side.get(first + row), ())) for row in range(15 if TILES[grid[tile]["type"]] == "URAM" else 5)] for side in near]


def fit(designs, grid, tables, at_place):
    fields, rows = {}, tables["BRAM", "CLB_IO_CLK"]
    values = {(f, b) for name, tokens in rows.items() if VALUES.search(name) for f, b, _ in tokens}
    for primitive in PRIMITIVES:
        items, orders = defaultdict(list), defaultdict(list)
        for design in designs:
            for tile, place, settings, pins in samples_of(design, primitive, grid):
                window = design.window(tile, "CLB_IO_CLK")
                items[place].append((derive(settings, primitive, pins), window.reshape(-1)))
                if primitive.startswith("RAMB"):
                    for name in ("INIT_A", "INIT_B", "SRVAL_A", "SRVAL_B"):
                        given = [settings[f"{name}[{i}]"] for i in range(18 if primitive == "RAMB18E2" else 36)]
                        orders[order_of(settings, primitive, name[-1])].append((given, [int(window[spot]) for spot in value_positions(rows, primitive, place, name)]))
        entry = fields[primitive] = {"places": {}}
        for place, cells in sorted(items.items()):
            bits = numpy.array([window for _, window in cells])
            columns, rules, unknown = solve([settings for settings, _ in cells], bits)
            result, unclear = {}, {}
            for at, choices in sorted(rules.items()):
                spot = divmod(at, HEIGHT[primitive])
                if primitive.startswith("RAMB") and spot in values or primitive == "URAM288" and (spot[0] != 4 or (spot[1] - 23) // 180 != place):
                    continue  # An UltraRAM site has the 180 bits from 23 of its own. Beyond them a rule only mirrors the next cell of a cascade.
                if len(choices) > 1:
                    unclear["%02d_%03d" % spot] = [choice if isinstance(choice, str) else " and ".join(choice) for choice in choices][:6]
                names = min(((choice,) if isinstance(choice, str) else choice for choice in choices), key=lambda names: (sum(map(len, names)), names))
                seen, ones = set(), set()
                for settings, window in cells:
                    code = tuple(settings.get(name) for name in names)
                    seen.add(code)
                    if window[at]:
                        ones.add(code)
                result["%02d_%03d" % spot] = {"settings": names, "set": sorted(ones, key=str), "clear": sorted(seen - ones, key=str)}
            entry["places"][str(place)] = result
            print(primitive, place, len(cells), "cells,", len(result), "positions,", len(unclear), "with more than one possible rule", unclear or "")
        if orders:
            entry["initial_values"] = {}
            for width, pairs in sorted(orders.items()):
                given, stored = (numpy.array(part) for part in zip(*pairs))
                order = [[i for i in range(given.shape[1]) if (given[:, i] == stored[:, j]).all()] for j in range(stored.shape[1])]
                if any(len(choice) != 1 for choice in order):
                    raise SystemExit(f"{primitive} width {width}: the order of the initial values is not determined")
                entry["initial_values"][width] = [choice[0] for choice in order]
    # Positions without a setting that show which places of a tile are in use.
    for kind, names in (("DSP", ("DSP48E2",)), ("BRAM", ("RAMB18E2", "RAMB36E2")), ("URAM", ("URAM288",))):
        ruled = {tuple(map(int, spot.split("_"))) for name in names for rules in fields[name]["places"].values() for spot in rules} | {(f, b + 48 * row) for flags in OUTPUTS for f, b in flags for row in range(15)}
        ruled |= values if kind == "BRAM" else set()
        used, windows = [], []
        for design in designs:
            for tile, marks in marks_of(design, grid, at_place).items():
                if TILES[grid[tile]["type"]] == kind:
                    used.append(marks)
                    windows.append(design.window(tile, "CLB_IO_CLK"))
        if not used:
            continue
        windows = numpy.array(windows)
        patterns = {mark: numpy.array([mark in marks for marks in used]) for mark in ("0", "1", "2", "3", "any", "36", "quiet")}
        result = {}
        for f, b in zip(*(axis.tolist() for axis in numpy.nonzero(windows.any(axis=0)))):
            if (f, b) not in ruled:
                result[f"{f:02d}_{b:03d}"] = next((mark for mark, pattern in patterns.items() if (windows[:, f, b] == pattern).all()), "open")
        fields[f"{kind} in use"] = result
        print(kind, result)
    return fields


def check(design, grid, fields, tables, at_place):
    """Compare whole tiles. Returns the counts and examples of differences."""
    count, examples, rows = Counter(), defaultdict(list), tables["BRAM", "CLB_IO_CLK"]
    wanted, covered = {}, {}
    pins = pins_of(design.folder)
    contents = {cell[0]: {key: number(value) for key, value in (field.split("=", 1) for field in cell[5:]) if re.fullmatch(r"INITP?_[0-9A-F]{2}", key) and value} for cell in design.cells if cell[1].startswith("RAMB")}
    for primitive in PRIMITIVES:
        cells = cells_of(design.folder, primitive)
        for name, (site, tile, settings) in cells.items():
            place = place_of(primitive, site)
            count[f"{primitive} cells"] += 1
            window = wanted.setdefault(tile, numpy.zeros((grid[tile]["bits"]["CLB_IO_CLK"]["frames"], HEIGHT[primitive]), bool))
            known = covered.setdefault(tile, numpy.zeros_like(window))
            derived = derive(settings, primitive, pins[name])
            for spot, rule in fields[primitive]["places"][str(place)].items():
                f, b = map(int, spot.split("_"))
                code = [derived.get(key) for key in rule["settings"]]
                if code in rule["set"]:
                    window[f, b] = True
                elif code not in rule["clear"]:
                    count["combination not seen before"] += 1
                    continue
                known[f, b] = True
            if primitive.startswith("RAMB"):
                for key in ("INIT_A", "INIT_B", "SRVAL_A", "SRVAL_B"):
                    order = fields[primitive]["initial_values"][order_of(settings, primitive, key[-1])]
                    for spot, source in zip(value_positions(rows, primitive, place, key), order):
                        window[spot] = bool(settings[f"{key}[{source}]"])
                        known[spot] = True
                # Contents: a whole block puts the even bits in its lower half and the odd bits in the upper one.
                memory, table = design.window(tile, "BLOCK_RAM"), tables["BRAM", "BLOCK_RAM"]
                given = contents[name]
                for half in (["LU"[place]] if primitive == "RAMB18E2" else "LU"):
                    for prefix, lines in (("INIT", 64), ("INITP", 8)):
                        for line in range(lines):
                            if f"RAMB18E2_{half}.{prefix}_{line:02X}[0]" not in table:
                                continue
                            for i in range(256):
                                if primitive == "RAMB18E2":
                                    bit = given.get(f"{prefix}_{line:02X}", 0) >> i & 1
                                else:
                                    whole = (line * 256 + i) * 2 + (half == "U")
                                    bit = given.get(f"{prefix}_{whole // 256:02X}", 0) >> whole % 256 & 1
                                f, b, _ = table[f"RAMB18E2_{half}.{prefix}_{line:02X}[{i}]"][0]
                                count["contents right" if memory[f, b] == bit else "contents wrong"] += 1
    taken = marks_of(design, grid, at_place)
    for tile, window in wanted.items():
        entry = grid[tile]
        for flags, rows_used in zip(OUTPUTS, routed_rows(design, grid, tile, at_place)):
            for row, routed in enumerate(rows_used):
                for f, b in flags:
                    window[f, b + 48 * row] = routed
                    covered[tile][f, b + 48 * row] = True
        for spot, mark in fields[f"{TILES[entry['type']]} in use"].items():
            f, b = map(int, spot.split("_"))
            window[f, b], covered[tile][f, b] = mark in taken[tile], True
        real = design.window(tile, "CLB_IO_CLK")
        count["positions right"] += int((covered[tile] & (window == real)).sum())
        for f, b in zip(*numpy.nonzero(covered[tile] & (window != real))):
            count["positions wrong"] += 1
            examples["wrong"].append(f"{tile} {f:02d}_{b:03d}")
        for f, b in zip(*numpy.nonzero(~covered[tile] & real)):
            count["set without a field"] += 1
            examples["without a field"].append(f"{f:02d}_{b:03d}")
    return count, examples


def main():
    command, grid, layout, folder, overlay, path, *folders = sys.argv[1:]
    grid, addresses, tables = json.loads(Path(grid).read_text()), addresses_of(layout), database(folder, overlay)
    # The interface tiles of a block stand to the right of a block RAM, to the left of a DSP and on both sides of an UltraRAM.
    columns = defaultdict(dict)
    for name, entry in grid.items():
        if entry["type"] in ("INT_INTF_L", "INT_INTF_R"):
            columns[entry["type"], entry["grid_x"]][int(re.search(r"Y(\d+)$", name)[1])] = name
    at_place = {}
    for kind, x in {(entry["type"], entry["grid_x"]) for entry in grid.values() if entry["type"] in TILES}:
        sides = {"BRAM": ["INT_INTF_L"], "DSP": ["INT_INTF_R"], "URAM": ["INT_INTF_R", "INT_INTF_L"]}[TILES[kind]]
        at_place[kind, x] = [columns[min((key for key in columns if key[0] == side), key=lambda key: abs(key[1] - x))] for side in sides]
    if command == "fit":
        fields = fit([Design(Path(name), grid, addresses) for name in folders], grid, tables, at_place)
        Path(path).write_text(json.dumps(fields, indent=None, separators=(", ", ": ")).replace('}, "', '},\n "') + "\n")
        return
    fields = json.loads(Path(path).read_text())
    for name in folders:
        count, examples = check(Design(Path(name), grid, addresses), grid, fields, tables, at_place)
        print(Path(name).name, dict(count), {key: Counter(re.sub(r".* ", "", item) for item in items).most_common(8) for key, items in examples.items()})


if __name__ == "__main__":
    main()
