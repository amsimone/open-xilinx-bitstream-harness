#!/usr/bin/env python3
"""Compare the rows of a Project U-Ray database with designs of build_design.tcl:
<database folder> <rows.json> <grid.json> <layout.json> <report.json> <design folder> ...

rows.json is families/usp/rows.json of the definitions, with the database revision and our corrections and additions.

pips      every routed pip whose tile type has rows must match its row, and every matching pip row must be a routed pip
lut       the 64 positions of every LUT in use against INIT, turned to the physical pins
settings  register, clock, multiplexer and carry rows of the CLBs against the cells and the site pips
explained share of the set positions outside the ECC that belong to a matching row, by tile type
A row TILE.FEATURE lists frame_bit positions of its tile, with ! for a clear one. A two-way pip has a row for each direction,
TILE.PIP.TARGET.SOURCE.FWD and .REV. Vivado's pip list does not tell the direction, so exactly one of them must match.
"""

from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import subprocess
import sys

import numpy

from frames import addresses_of, read

FAMILY = "zynqusp"


def tokens_of(text):
    return tuple((int(token.lstrip("!").split("_")[0]), int(token.split("_")[1]), not token.startswith("!")) for token in text.split())


def database(folder, overlay=None):
    """{tile type: {feature: ((frame, bit, value), ...)}} of the tables with their own tile type in the file name."""
    overlay = json.loads(Path(overlay).read_text())
    revision = overlay["base"]["revision"]
    show = lambda path: subprocess.run(["git", "-C", folder, "show", f"{revision}:{path}"], check=True, capture_output=True, text=True).stdout
    result = {}
    for name in subprocess.run(["git", "-C", folder, "ls-tree", "--name-only", revision, f"{FAMILY}/"], check=True, capture_output=True, text=True).stdout.split():
        match = re.fullmatch(rf"{FAMILY}/segbits_(\w+?)(\.block_ram)?\.db", name)
        if not match:
            continue
        rows = result.setdefault((match[1].upper(), "BLOCK_RAM" if match[2] else "CLB_IO_CLK"), {})
        for line in show(name).splitlines():
            feature, _, tokens = line.partition(" ")
            rows[feature.split(".", 1)[1]] = tokens_of(tokens)
    for kind, rows in list(overlay["replace"].items()) + list(overlay["add"].items()):
        result.setdefault((kind, "CLB_IO_CLK"), {}).update({feature: tokens_of(tokens) for feature, tokens in rows.items()})
    return result


PASSES = [[address >> pin & 1 for address in range(32)] for pin in range(5)]


class Design:
    def __init__(self, folder, grid, addresses):
        self.folder, self.grid = folder, grid
        self.index = {address: at for at, address in enumerate(addresses)}
        frames = read(folder / "design.bit", addresses)
        self.bits = numpy.unpackbits(frames.astype("<u4").view("u1").reshape(len(frames), -1), axis=1, bitorder="little").astype(bool)
        logic = numpy.array(addresses) >> 24 == 0
        self.bits[logic, 45 * 32:45 * 32 + 48] = False
        self.pips = defaultdict(set)
        for line in (folder / "pips.tsv").read_text().splitlines():
            tile, pip = line.split("\t")[1].split("/", 1)
            source, target = re.fullmatch(r"[^.]+\.(.+?)(?:<<)?->>?(.+)", pip).groups()
            self.pips[tile].add(f"PIP.{target}.{source}")
        self.sites = {site: (tile, kind) for tile, entry in grid.items() for site, kind in entry["sites"].items()}
        self.cells = [line.split("\t") for line in (folder / "cells.tsv").read_text().splitlines()]
        self.pins = defaultdict(dict)
        for line in (folder / "pins.tsv").read_text().splitlines():
            cell, pin, physical = line.split("\t")
            for place in physical.split():
                site, bel, name = place.split("/")
                self.pins[cell, bel][name] = pin

    def window(self, tile, block):
        """The bits of a tile, one row per frame."""
        place = self.grid[tile]["bits"][block]
        at = self.index[place["address"]]
        return self.bits[at:at + place["frames"], place["first"] * 16:(place["first"] + place["halves"]) * 16]


def expected_lut(init, size, names):
    """INIT of a LUT with size inputs, turned to the physical address A6..A1. names: physical pin to logical pin."""
    inputs = {int(pin[1:]): int(name[1]) - 1 for name, pin in names.items() if re.fullmatch(r"I\d", pin) and re.fullmatch(r"A\d", name)}
    return [init >> sum((address >> at & 1) << i for i, at in inputs.items()) & 1 for address in range(64)]


def number(text):
    return int(text.split("'h")[1], 16) if "'h" in text else int(text.split("'b")[1], 2) if "'b" in text else int(text, 0)


def main():
    folder, overlay, grid, layout, report, *designs = sys.argv[1:]
    grid, addresses, tables = json.loads(Path(grid).read_text()), addresses_of(layout), database(folder, overlay)
    muxes = {}
    summary = {"designs": {}, "wrong_rows": {}, "rows_seen": {}}
    seen, wrong = defaultdict(set), Counter()
    for path in map(Path, designs):
        design, count, examples = Design(path, grid, addresses), Counter(), defaultdict(list)
        note = lambda what, *where: (count.update([what]), examples[what].append(" ".join(map(str, where))) if len(examples[what]) < 12 else None)
        settings, luts = defaultdict(set), {}
        for line in (path / "sitepips.tsv").read_text().splitlines():
            site, used = (line.split("\t") + [""])[:2]
            tile, kind = design.sites[site]
            if kind.startswith("SLICE"):
                settings[tile] |= {f"{bel}.{pin}" for bel, pin in re.findall(r"/((?:FF|OUT)MUX\w+):(\w+)", used)}
        for name, primitive, bel, site, tile, *values in design.cells:
            values = dict(value.split("=", 1) for value in values)
            bel = bel.split(".")[-1]
            kind = grid[tile]["type"]
            if not kind.startswith("CLE"):
                continue
            if re.fullmatch(r"LUT[1-6]", primitive):
                luts.setdefault((tile, bel[0]), []).append((bel[1], expected_lut(number(values["INIT"]), int(primitive[3]), design.pins[name, bel])))
            elif primitive[:3] in ("FDR", "FDS", "FDC", "FDP", "LDC", "LDP"):
                half = "ABCD" if bel[0] in "ABCD" else "EFGH"
                second = "2" if bel.endswith("2") else ""
                settings[tile] |= {f"{bel}.INIT.V{number(values['INIT'])}", f"{bel}.SRVAL.V{int(primitive[2:4] in ('SE', 'PE'))}",
                                   f"{half}FF.SYNC.{'SYNC' if primitive in ('FDRE', 'FDSE') else 'ASYNC'}", f"{half}FF.MODE.{'LATCH' if primitive[0] == 'L' else 'FF'}",
                                   # An active-high latch is an inverted clock.
                                   f"{half}FF.CLKINV.V{1 - number(values.get('IS_G_INVERTED') or '0') if primitive[0] == 'L' else number(values.get('IS_C_INVERTED') or '0')}"}
            elif re.match(r"SRL|RAM[SD]", primitive) and "LUT" in bel:
                settings[tile] |= {f"{bel[0]}LUT.MODE.{'SRL' if primitive.startswith('SRL') else 'RAM'}", f"LCLKINV.V{number(values.get('IS_WCLK_INVERTED') or values.get('IS_CLK_INVERTED') or '0')}"}
            elif primitive == "CARRY8":
                settings[tile].add(f"CARRY8.CARRY_TYPE.{values['CARRY_TYPE']}")
        for (tile, letter), parts in luts.items():
            rows = tables.get((grid[tile]["type"], "CLB_IO_CLK"))
            if not rows:
                continue
            window = design.window(tile, "CLB_IO_CLK")
            real = [int(window[rows[f"{letter}LUT.INIT[{i}]"][0][:2]]) for i in range(64)]
            halves = {half: table for half, table in parts}
            if len(halves) == 1 and "6" in halves:
                good = real == halves["6"]
                # The lower half may pass one signal to the carry chain or a register. Vivado has no cell or site pip for it.
                if not good and real[32:] == halves["6"][32:] and real[:32] in PASSES:
                    note("lut passes a signal", tile, letter, f"A{PASSES.index(real[:32]) + 1}")
                    good = True
            else:  # O5 uses addresses 0 to 31, O6 the upper half
                good = real[:32] == halves["5"][:32] and ("6" not in halves or real[32:] == halves["6"][32:])
            note("lut right" if good else "lut wrong", tile, letter, sorted(halves))
        for tile, wanted in settings.items():
            rows = tables.get((grid[tile]["type"], "CLB_IO_CLK"))
            window = design.window(tile, "CLB_IO_CLK") if rows else None
            for feature in wanted if rows else ():
                if feature not in rows:
                    note("setting without row", re.sub(r"\d+", "#", feature))
                    continue
                good = all(window[f, b] == v for f, b, v in rows[feature])
                note("setting right" if good else "setting wrong", grid[tile]["type"], feature, tile)
                if good:
                    seen[grid[tile]["type"]].add(feature)
                else:
                    wrong[grid[tile]["type"], feature] += 1
        explained, total = Counter(), Counter()
        for tile, entry in grid.items():
            for block, place in entry["bits"].items():
                window = design.window(tile, block)
                rows = tables.get((entry["type"], block), {})
                routed = design.pips.get(tile, set())
                if not window.any() and not routed:
                    continue
                key = f"{entry['type']} {block}"
                total[key] += int(window.sum())
                mask = numpy.zeros_like(window)
                matching = set()
                if block == "BLOCK_RAM" and rows:
                    for ((f, b, v),) in rows.values():
                        mask[f, b] = True
                else:
                    ones = set(zip(*(axis.tolist() for axis in numpy.nonzero(window))))
                    index = muxes.setdefault((entry["type"], block), {})
                    if not index:
                        for feature, tokens in rows.items():
                            wants = [(f, b) for f, b, v in tokens if v]
                            if wants:
                                index.setdefault(wants[0], []).append((feature, wants, [(f, b) for f, b, v in tokens if not v]))
                    for spot in ones:
                        for feature, wants, clear in index.get(spot, ()):
                            if all(w in ones for w in wants) and not any(c in ones for c in clear):
                                matching.add(feature)
                                for f, b in wants:
                                    mask[f, b] = True
                explained[key] += int((window & mask).sum())
                if block == "CLB_IO_CLK" and any(feature.startswith("PIP.") for feature in rows):
                    for pip in routed:
                        if f"{pip}.FWD" in rows:
                            ways = {f"{pip}.FWD", f"{pip}.REV"} & matching
                            if len(ways) == 1:
                                count["two-way pip right"] += 1
                                seen[entry["type"]] |= ways
                            else:
                                note("two-way pip wrong", tile, pip, sorted(ways))
                        elif pip not in rows:
                            note(f"pip without row {entry['type']}", tile, pip)
                        elif pip in matching or all(window[f, b] == v for f, b, v in rows[pip]):
                            count["pip right"] += 1
                            seen[entry["type"]].add(pip)
                        else:
                            note("pip wrong", tile, pip)
                            wrong[entry["type"], pip] += 1
                    for feature in matching:
                        if feature.startswith("PIP.") and re.sub(r"\.(FWD|REV)$", "", feature) not in routed:
                            note("pip row without a routed pip", tile, feature)
                elif routed:
                    count[f"pip in tile without rows {entry['type']}"] += len(routed)
        summary["designs"][path.name] = {"counts": dict(sorted(count.items())), "examples": examples, "set": sum(total.values()), "explained": sum(explained.values()),
                                         "by_tile_type": {key: [explained[key], total[key]] for key in sorted(total, key=lambda key: explained[key] - total[key])}}
        print(path.name, dict(sorted(count.items())), f"explained {sum(explained.values())} of {sum(total.values())}", flush=True)
    summary["wrong_rows"] = {f"{kind}.{feature}": times for (kind, feature), times in wrong.most_common()}
    summary["rows_seen"] = {kind: len(features) for kind, features in seen.items()}
    Path(report).write_text(json.dumps(summary, indent=1) + "\n")


if __name__ == "__main__":
    main()
