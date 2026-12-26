#!/usr/bin/env python3
"""Rows for the UltraScale+ clock tiles, and a check that predicts these tiles completely:
rows  <pips.tsv> <database folder> <rows.json>                                    write the rows of the clock tiles into rows.json
check <database folder> <rows.json> <grid.json> <layout.json> <report.json> <design folder> ...

pips.tsv lists the pips of one tile of every type: type, tile, pip. The rows follow from these rules, which came from random designs of
generate_clock_design.py:

- CMT_L has 24 tracks. Track t is number k = t mod 6 of group t div 6. Each group has two frames, the first for even k and the second for
  odd k, and the positions step with k div 2.
- A 24-input multiplexer (24_ENC) stores 8 * (n div 6) + n mod 6 + 1 for input n, and a 16-input one 8 * (n div 4) + n mod 4 + 1.
- The driver of a long clock wire (HROUTE, VROUTE, VDISTR, HDISTR) inverts the clock. Vivado corrects this at the next buffer: the
  I inversion of a BUFGCE, BUFGCE_DIV, BUFGCTRL or BUFCE_LEAF is stored flipped when an odd number of them lies on its way.
- BUFCE_ROW_FSR drives HDISTR without a pip of that name, and inverts as well.
- A control pin with an inverter that is tied to 0 is stored as an inverted 1.
- A wire that carries a clock through a tile has a position of its own, set even if no pip of that tile uses the wire.
- The row buffers have a programmable delay from 0 to 7 and the leaf buffers one of 0, 1, 2, 4 and 8. The ROUTE text of a net shows them, for a leaf only if it is not 0.
- A two-way pip stores its direction. The direction follows from the source of the clock.

check compares every position of a tile with the prediction. wrong counts predicted positions that are clear, unexplained set
positions that nothing predicts.
"""

from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import re
import sys

import numpy

from check_rows import Design, database
from frames import addresses_of

FIRST, SECOND = (7, 5, 8, 10), (6, 4, 9, 11)
CONTROL_FRAME = (7, 6, 5, 4, 8, 9, 10, 11)
DIVIDER_FRAMES = ((7, 6), (5, 4), (8, 9), (10, 11))
TWINS = {"RCLK_CLEL_L_R": "RCLK_CLEL_L_L", "RCLK_RCLK_URAM_INTF_L_FT": "RCLK_BRAM_INTF_TD_L"}
LONG = re.compile(r"CLK_(HROUTE|VROUTE|VDISTR|HDISTR)_?(BOT|TOP|L|R|ONE|ZERO|CORE_OPT)?_?\d*(_\d+)?$")
# The site of CLK_LEAF_SITES_n in its tile, from Vivado
LEAVES = [f"BUFCE_LEAF_{place}" for place in "X0Y0 X1Y0 X1Y2 X0Y2 X5Y0 X4Y0 X3Y0 X2Y0 X2Y2 X3Y2 X4Y2 X5Y2 X6Y0 X7Y0 X0Y1 X1Y1 X1Y3 X0Y3 X7Y2 X6Y2 X5Y1 X4Y1 X3Y1 X2Y1 X2Y3 X3Y3 X4Y3 X5Y3 X6Y1 X7Y1 X7Y3 X6Y3".split()]


def track(t):
    """(frame of the track, the other frame of its group, step)"""
    group, k = divmod(t, 6)
    return (SECOND, FIRST)[k % 2 == 0][group], (FIRST, SECOND)[k % 2 == 0][group], k // 2


def coded(t, base, code):
    """Set positions of the five code bits of a multiplexer with its first position at base."""
    own, other, step = track(t)
    k = t % 6
    first, second = FIRST[t // 6], SECOND[t // 6]
    low = base + 6 + 3 * step
    places = ((first, low), (second, low), (first, low + 1)) if k % 2 == 0 else ((second, low + 1), (first, low + 2), (second, low + 2))
    return [spot for i, spot in enumerate(places + ((first, base + k), (second, base + k))) if code >> i & 1]


def numbers(pips, pattern):
    return sorted({int(match[1]) for pip in pips if (match := re.fullmatch(pattern, pip))})


def clock_tile(pips):
    """{feature: set positions} of CMT_L. pips are named PIP.target.source."""
    targets = {pip.split(".")[1] for pip in pips} | {pip.split(".")[2] for pip in pips}
    buffers = numbers(targets, r"CLK_BUFGCE_(\d+)_CLK_IN")
    controls = numbers(targets, r"CLK_BUFGCTRL_WITH_OPTINVS_(\d+)_CLK_OUT")
    dividers = numbers(targets, r"CLK_BUFGCE_DIV_WITH_OPTINVS_(\d+)_CLK_OUT")
    row_of = {int(match[2]): int(match[1]) for pip in pips if (match := re.fullmatch(r"PIP\.CLK_BUFCE_ROW_(\d+)_CLK_IN\.CLK_VDISTR_BOT(\d+)", pip))}
    fabric = {match[1]: match[2] for pip in pips if (match := re.fullmatch(r"PIP\.CLK_BUFGCE_(\d+)_CLK_IN\.(CLK_CMT_MUX_3TO1_\d+_CLK_OUT)", pip))}
    result = {}
    for t in range(24):
        own, other, step = track(t)
        group, k = divmod(t, 6)
        mux = lambda i: f"CLK_CMT_MUX_2TO1_{8 * t + i}_CLK_OUT"
        big = f"CLK_CMT_MUX_16_ENC_{t}_CLK_OUT"
        at = lambda bit: (own, bit + step)
        result |= {f"WIRE.CLK_{wire}.USED": [at(bit)] for wire, bit in ((f"HROUTE_1_{t}", 1493), (f"HROUTE_0_{t}", 1496), (f"VDISTR_BOT{t}", 1511), (f"VDISTR_TOP{t}", 1514))}
        # The distribution part is mirrored in the third group, where the two frames change roles.
        if group == 2:
            swapped = (track(t)[1], 1398 + (k + 1) // 2)
            used, driven = [(swapped[0], 1404 + (k + 1) // 2)], [swapped, (swapped[0], swapped[1] + 15)]
            row = [(8, 1365 + step), (9, 1407 + step)] if k % 2 == 0 else [(9, 1365 + step), (8, 1408 + step)]
        else:
            low = 1377 if group == 0 else 1427
            used, driven = [at(low)], [at(1371), at(1386)] if group == 0 else [at(1421), at(1436)]
            row = [at(1365), at(1380 if group == 0 else 1430)]
        result[f"WIRE.CLK_HDISTR_0_{t}.USED"] = used
        result[f"PIP.CLK_HDISTR_0_{t}.{mux(1)}"] = driven
        result[f"PIP.{mux(1)}.{mux(4)}"] = driven
        result[f"PIP.{mux(4)}.{big}"] = []
        line = f"CLK_BUFCE_ROW_{row_of[t]}"
        result[f"PIP.{mux(4)}.{line}_CLK_OUT"] = row
        result[f"PIP.{line}_CLK_OUT.{line}_CLK_IN"] = row
        result[f"PIP.{line}_CLK_IN.CLK_VDISTR_BOT{t}"] = row
        result[f"PIP.{line}_CLK_IN.CLK_VDISTR_TOP{t}"] = row + [at(1517)]
        enable = (own, (1439, 1488, 1489)[step])
        for wire, i, on, select, through in ((f"HROUTE_1_{t}", 2, enable, 1499, f"HROUTE_0_{t}"), (f"HROUTE_0_{t}", 3, at(1490), 1502, f"HROUTE_1_{t}"),
                                             (f"VDISTR_BOT{t}", 6, at(1505), 1520, f"VDISTR_TOP{t}"), (f"VDISTR_TOP{t}", 7, at(1508), 1523, f"VDISTR_BOT{t}")):
            result[f"PIP.CLK_{wire}.{mux(i)}"] = [on]
            result[f"PIP.{mux(i)}.CLK_{through}"] = [on]
            result[f"PIP.{mux(i)}.{big}"] = [on, at(select)]
        sources = [f"CLK_BUFGCE_{buffers[t]}"] + [f"CLK_BUFGCTRL_WITH_OPTINVS_{n}" for n in controls] + [f"CLK_BUFGCE_DIV_WITH_OPTINVS_{n}" for n in dividers]
        for n, source in enumerate(sources):
            result[f"PIP.{big}.{source}_CLK_OUT"] = coded(t, 1569, 8 * (n // 4) + n % 4 + 1)
        # The input of the buffer
        pin, second_big = f"CLK_BUFGCE_{buffers[t]}_CLK_IN", f"CLK_CMT_MUX_24_ENC_{2 * t + 1}_CLK_OUT"
        first, second = FIRST[group], SECOND[group]
        through = [((first, 1593 + 3 * step) if k % 2 == 0 else (second, 1594 + 3 * step))]
        result[f"PIP.{pin}.{second_big}"] = through
        for n in range(24):
            result[f"PIP.{second_big}.CLK_HROUTE_0_{n}"] = coded(t, 1617, 8 * (n // 6) + n % 6 + 1)
        small = (((second, 1584), (second, 1593), (first, 1584), (first, 1594)), ((second, 1585), (second, 1595), (first, 1586), (first, 1595)))[k % 2]
        source = fabric[str(buffers[t])]
        result[f"PIP.{pin}.{source}"] = [(frame, bit + 3 * step) for frame, bit in small]
        # The input before it takes a fabric signal or the feedback of one of the two PLLs
        for start, spots in (("CLK_INT", [(second, 1563 + k)]), ("CMT_TXPLL_WITH_MEM_86_CLKFBOUT", []), ("CMT_TXPLL_WITH_MEM_87_CLKFBOUT", [(first, 1563 + k)])):
            result |= {pip: spots for pip in pips if pip.startswith(f"PIP.{source}.{start}")}
        low = 1347 + 3 * step
        delay = ((first, low), (second, low), (first, low + 1)) if k % 2 == 0 else ((second, low + 1), (first, low + 2), (second, low + 2))
        result |= {f"BUFCE_ROW_{row_of[t]}.DELAY.{1 << i}": [spot] for i, spot in enumerate(delay)}
        ce_type = (other, 1542 + (k + 1) // 2)
        result |= {f"BUFGCE{t}.CE_TYPE.ASYNC": [ce_type], f"BUFGCE{t}.IS_CE_INVERTED.V1": [at(1548)], f"BUFGCE{t}.IS_I_INVERTED.V1": [at(1551)]}
    for n, frame in enumerate(CONTROL_FRAME):
        partner = {7: 6, 6: 7, 5: 4, 4: 5, 8: 9, 9: 8, 10: 11, 11: 10}[frame]
        names = ("USED", "PRESELECT_I0.FALSE", "PRESELECT_I1.TRUE", "IS_I0_INVERTED.V1", "IS_I1_INVERTED.V1", "IS_CE0_INVERTED.V1", "IS_CE1_INVERTED.V1", "INIT_OUT.1", "IS_IGNORE0_INVERTED.V1", "IS_IGNORE1_INVERTED.V1")
        result |= {f"BUFGCTRL{n}.{name}": [(frame, 1526 + i)] for i, name in enumerate(names)}
        result |= {f"BUFGCTRL{n}.IS_S{i}_INVERTED.V1": [(partner, 1536 + n % 2 + i)] for i in (0, 1)}
        # An input can take the output of the BUFGCTRL before or after it in the ring of eight.
        name = f"CLK_BUFGCTRL_WITH_OPTINVS_{controls[n]}_CLK"
        for i in (0, 1):
            for step, frame, start in ((-1, SECOND[n // 2], 1538), (1, FIRST[n // 2], 1539)):
                result[f"PIP.{name}_I{i}.CLK_BUFGCTRL_WITH_OPTINVS_{controls[(n + step) % 8]}_CLK_OUT"] = [(frame, start + n % 2 + 2 * i)]
    for n, (first, second) in enumerate(DIVIDER_FRAMES):
        result |= {f"BUFGCE_DIV{n}.BUFGCE_DIVIDE.{value}": [spot for i, spot in enumerate(((second, 1545), (first, 1546), (second, 1546))) if value - 1 >> i & 1] for value in range(1, 9)}
        result |= {f"BUFGCE_DIV{n}.IS_CE_INVERTED.V1": [(second, 1547)], f"BUFGCE_DIV{n}.IS_CLR_INVERTED.V1": [(first, 1536)], f"BUFGCE_DIV{n}.IS_I_INVERTED.V1": [(first, 1547)]}
    return result


def row_delays(kind):
    """The programmable delay of the row buffers in the tiles between the clock regions' edges, a number of three bits."""
    frames = {"CLE": {0: 9}, "DSP": {0: 4, 2: 5}, "BRA": {0: 0, 2: 1, 4: 2, 6: 3}, "RCL": {0: 0, 2: 1, 4: 2, 6: 3}}[kind.removeprefix("RCLK_")[:3]]
    return {f"BUFCE_ROW_FSR_{n}.DELAY.{1 << i}": [(frame, 35 + i)] for n, frame in frames.items() for i in range(3)}


def two_way_tile(first, second, target, source):
    """Tiles that only connect 24 wires on the left with 24 on the right, or not. The third form of the names is target.source."""
    result = {}
    for t in range(24):
        bit = 2 * (23 - t)
        left, right = f"{source}{t}", f"{target}{t}"
        result[f"WIRE.{left}.USED"], result[f"WIRE.{right}.USED"] = [(first, bit)], [(second, bit)]
        result[f"PIP.{right}.{left}.FWD"], result[f"PIP.{right}.{left}.REV"] = [(second, bit + 1)], [(first, bit + 1)]
    return result


class Clocks:
    """The clock nets of a design. driver[node] = (tile, target wire, source wire, source node)"""

    def __init__(self, folder):
        self.node, self.wires = {}, defaultdict(set)
        for line in (folder / "clockwires.tsv").read_text().splitlines():
            _, wire, node = line.split("\t")
            self.node[wire] = node
            tile, name = wire.split("/", 1)
            self.wires[tile].add(name)
        self.driver, self.way, open_pips = {}, {}, []
        for line in (folder / "pips.tsv").read_text().splitlines():
            tile, pip = line.split("\t")[1].split("/", 1)
            a, both, b = re.fullmatch(r"[^.]+\.(.+?)(<<)?->>?(.+)", pip).groups()
            if f"{tile}/{a}" in self.node and f"{tile}/{b}" in self.node:
                if both:
                    open_pips.append((tile, a, b))
                else:
                    self.driver.setdefault(self.node[f"{tile}/{b}"], (tile, b, a, self.node[f"{tile}/{a}"]))
        while open_pips:  # a two-way pip drives the node that nothing else drives
            left = []
            for tile, a, b in open_pips:
                x, y = self.node[f"{tile}/{a}"], self.node[f"{tile}/{b}"]
                if (x in self.driver) == (y in self.driver):
                    left.append((tile, a, b))
                elif x in self.driver:
                    self.driver[y], self.way[tile, f"PIP.{b}.{a}"] = (tile, b, a, x), "FWD"
                else:
                    self.driver[x], self.way[tile, f"PIP.{b}.{a}"] = (tile, a, b, y), "REV"
            if len(left) == len(open_pips):
                break
            open_pips = left
        self.unresolved = len(open_pips)

    def flips(self, wire):
        """How many drivers of long wires lie between the last buffer and this wire."""
        count, node = 0, self.node[wire]
        while node in self.driver:
            _, target, source, node = self.driver[node]
            if re.search(r"BUFG\w*_CLK_OUT$", target):
                break
            count += bool(LONG.match(target)) or bool(re.search(r"BUFCE_ROW_FSR_\d+_CLK_OUT$", target))
            if re.search(r"BUFG\w*_CLK_OUT$", source):
                break
        return count


def site_index(grid, tile, site):
    kind = grid[tile]["sites"][site]
    order = lambda name: tuple(int(part) for part in re.search(r"X(\d+)Y(\d+)$", name).groups()[::-1])
    return sorted((name for name, other in grid[tile]["sites"].items() if other == kind), key=order).index(site)


def rows(pips_path, database_folder, rows_path):
    by_type = defaultdict(set)
    for line in Path(pips_path).read_text().splitlines():
        kind, _, pip = line.split("\t")[:3]
        source, target = re.fullmatch(r"[^.]+\.(.+?)(?:<<)?->>?(.+)", pip).groups()
        by_type[kind].add(f"PIP.{target}.{source}")
    made = {"CMT_L": clock_tile(by_type["CMT_L"]),
            "RCLK_CLEM_CLKBUF_L": two_way_tile(12, 13, "CLK_HROUTE_R", "CLK_HROUTE_L"),
            "RCLK_RCLK_XIPHY_INNER_FT": two_way_tile(2, 3, "CLK_HDISTR_ONE", "CLK_HDISTR_ZERO")}
    for kind in by_type:
        if re.fullmatch(r"RCLK_(CLE[LM]_[LR](_[LR])?|DSP_INTF_[LR]|BRAM_INTF_(TD_)?[LR]|RCLK_URAM_INTF_L_FT)", kind):
            made[kind] = row_delays(kind)
    made["RCLK_RCLK_INTF_LEFT_TERM_DA6_FT"] = {f"WIRE.CLK_HROUTE{n}.USED": [(9, 46 - 2 * n)] for n in range(24)}
    # These types hold the same circuits at the same places as a type that Project U-Ray describes.
    for kind, twin in TWINS.items():
        source = Path(database_folder) / f"zynqusp/segbits_{twin.lower()}.db"
        for line in source.read_text().splitlines():
            name, *tokens = line.split()
            made[kind][name.split(".", 1)[1]] = [tuple(map(int, token.split("_"))) for token in tokens if token[0] != "!"]
            if any(token[0] == "!" for token in tokens):
                made[kind][name.split(".", 1)[1]] = tokens
    document = json.loads(Path(rows_path).read_text())
    for kind, features in made.items():
        unknown = [name for name in features if name.startswith("PIP.") and kind not in TWINS and re.sub(r"\.(FWD|REV)$", "", name) not in by_type[kind]]
        if unknown:
            raise SystemExit(f"{kind} has no pip {unknown[:5]}")
        document["add"].setdefault(kind, {}).update({name: " ".join(sorted({spot if isinstance(spot, str) else f"{spot[0]:02d}_{spot[1]:02d}" for spot in spots})) for name, spots in sorted(features.items())})
    document["format"] = document["format"].split(" In the clock tiles")[0] + " In the clock tiles CMT_L, RCLK_CLEM_CLKBUF_L and RCLK_RCLK_XIPHY_INNER_FT the rows list only the set positions, and a row without positions changes nothing."
    Path(rows_path).write_text(json.dumps(document, indent=1) + "\n")
    print({kind: len(features) for kind, features in made.items()})


def check(folder, overlay, grid_path, layout, report, designs):
    grid, tables = json.loads(Path(grid_path).read_text()), database(folder, overlay)
    addresses, summary, seen = addresses_of(layout), {}, defaultdict(set)
    for path in map(Path, designs):
        design, clocks, count, examples = Design(path, grid, addresses), Clocks(path), Counter(), defaultdict(Counter)
        cells = defaultdict(list)
        tied = {(cell, pin): value for cell, pin, value in csv.reader((path / "blockpins.tsv").open(), delimiter="\t")}
        for name, primitive, bel, site, tile, *values in design.cells:
            cells[tile].append((name, site, primitive, dict(value.split("=", 1) for value in values)))
        buffers = defaultdict(dict)
        for tile, wire, delay in csv.reader((path / "clockdelays.tsv").open(), delimiter="\t"):
            buffers[tile][wire] = int(delay)
        for tile, entry in grid.items():
            kind = entry["type"]
            if kind != "CMT_L" and not kind.startswith("RCLK") or "CLB_IO_CLK" not in entry["bits"]:
                continue
            table, window = tables.get((kind, "CLB_IO_CLK"), {}), design.window(tile, "CLB_IO_CLK")
            wanted = defaultdict(list)

            def want(feature, optional=False):
                if feature in table:
                    seen[kind].add(feature)
                    for f, b, value in table[feature]:
                        if value:
                            wanted[f, b].append(feature)
                elif not optional:
                    count[f"without a row {kind}"] += 1
                    examples["without a row", kind][re.sub(r"\d+", "#", feature)] += 1

            for wire in clocks.wires[tile]:
                want(f"WIRE.{wire}.USED" if f"WIRE.{wire}.USED" in table else f"WIRE.{wire}.USED.V1", True)
            for pip in design.pips.get(tile, ()):
                if f"{pip}.FWD" in table:
                    want(f"{pip}.{clocks.way.get((tile, pip), 'unknown')}")
                else:
                    want(pip)
            for wire, delay in buffers[tile].items():
                if match := re.fullmatch(r"CLK_(BUFCE_ROW(?:_FSR)?_\d+)_CLK_OUT", wire):
                    for i in range(3):
                        if delay >> i & 1:
                            want(f"{match[1]}.DELAY.{1 << i}")
            flipped = lambda values, name, wire: (int((values.get(name) or "0")[-1]) + clocks.flips(f"{tile}/{wire}")) % 2
            targets = {pip.split(".")[1]: pip.split(".")[2] for pip in design.pips.get(tile, ())}
            if kind == "CMT_L":
                pins = [int(match[1]) for name in table if (match := re.fullmatch(r"PIP\.CLK_BUFGCE_(\d+)_CLK_IN\.CLK_CMT_MUX_24_ENC_\d+_CLK_OUT", name))]
                pins.sort()
                controls = numbers(table, r"PIP\.CLK_BUFGCTRL_WITH_OPTINVS_(\d+)_CLK_I0\..*")
                for cell, site, primitive, values in cells[tile]:
                    n = site_index(grid, tile, site)
                    if primitive == "BUFGCE":
                        inputs = {"IS_I_INVERTED": f"CLK_BUFGCE_{pins[n]}_CLK_IN"}
                        names = ["IS_CE_INVERTED"]
                        if values["CE_TYPE"] == "ASYNC":
                            want(f"BUFGCE{n}.CE_TYPE.ASYNC")
                    elif primitive == "BUFGCE_DIV":
                        inputs = {"IS_I_INVERTED": f"CLK_BUFGCE_{pins[6 * n + 5]}_CLK_IN"}
                        names = ["IS_CE_INVERTED", "IS_CLR_INVERTED"]
                        want(f"BUFGCE_DIV{n}.BUFGCE_DIVIDE.{values['BUFGCE_DIVIDE']}")
                    elif primitive == "BUFGCTRL":
                        inputs = {f"IS_I{i}_INVERTED": f"CLK_BUFGCTRL_WITH_OPTINVS_{controls[n]}_CLK_I{i}" for i in (0, 1)}
                        names = [f"IS_{pin}_INVERTED" for pin in ("CE0", "CE1", "S0", "S1", "IGNORE0", "IGNORE1")]
                        want(f"BUFGCTRL{n}.USED")
                        for feature, wish in (("PRESELECT_I0", "0"), ("PRESELECT_I1", "1"), ("INIT_OUT", "1")):
                            if values[feature] == wish:
                                want(f"BUFGCTRL{n}.{feature}." + {"0": "FALSE", "1": "TRUE"}[wish] if feature != "INIT_OUT" else f"BUFGCTRL{n}.INIT_OUT.1")
                    else:
                        count[f"cell without rows {primitive}"] += 1
                        continue
                    for name in names:
                        if int((values.get(name) or "0")[-1]) ^ (tied.get((cell, name[3:-9])) == "0"):
                            want(f"{primitive}{n}.{name}.V1")
                    for name, wire in inputs.items():
                        if f"{tile}/{wire}" not in clocks.node:
                            count["buffer input without a known wire"] += 1
                        elif flipped(values, name, wire):
                            want(f"{primitive}{n}.{name}.V1")
            elif kind.startswith("RCLK_INT_"):
                for target in targets:
                    if match := re.fullmatch(r"CLK_LEAF_SITES_(\d+)_CLK_IN", target):
                        leaf = f"{LEAVES[int(match[1])]}.BUFCE_LEAF"
                        want(f"{leaf}.IN_USE.V1")
                        want(f"{leaf}.DELAY_TAP.V{buffers[tile].get(f'CLK_LEAF_SITES_{match[1]}_CLK_LEAF', 0)}")
                        if clocks.flips(f"{tile}/{target}") % 2:
                            want(f"{leaf}.IINV.V1")
            predicted = numpy.zeros_like(window)
            for f, b in wanted:
                predicted[f, b] = True
            count["tiles"] += 1
            count[f"right {kind}"] += int((predicted & window).sum())
            for what, mask in (("wrong", predicted & ~window), ("unexplained", window & ~predicted)):
                if mask.any():
                    count[f"{what} {kind}"] += int(mask.sum())
                    for f, b in zip(*(axis.tolist() for axis in numpy.nonzero(mask))):
                        examples[what, kind][f"{f:02d}_{b:02d}" + (" " + re.sub(r"(?<=_)\d+", "#", wanted[f, b][0]) if what == "wrong" else "")] += 1
        summary[path.name] = dict(sorted(count.items()))
        print(path.name, "unresolved ways", clocks.unresolved, {key: value for key, value in summary[path.name].items() if not key.startswith("right")}, "right", sum(value for key, value in count.items() if key.startswith("right")))
        if len(designs) == 1:
            for key, value in examples.items():
                print("   ", key, value.most_common(14))
    # A row that no design used is only a guess from the pattern of the others.
    added = json.loads(Path(overlay).read_text())["add"]
    unused = {kind: sorted(name for name, tokens in added[kind].items() if tokens and name not in seen[kind]) for kind in added if kind == "CMT_L" or kind.startswith("RCLK")}
    print("rows with positions:", {kind: f"{sum(1 for tokens in added[kind].values() if tokens) - len(names)} used, {len(names)} not used" for kind, names in unused.items()})
    Path(report).write_text(json.dumps({"designs": summary, "rows_not_used": unused}, indent=1) + "\n")


if __name__ == "__main__":
    if sys.argv[1] == "rows":
        rows(*sys.argv[2:])
    else:
        check(*sys.argv[2:7], sys.argv[7:])
