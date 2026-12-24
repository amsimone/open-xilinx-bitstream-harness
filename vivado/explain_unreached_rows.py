#!/usr/bin/env python3
"""Give a reason for every database row that no design reaches (XC7_PART). Rows without one are listed as open.

<coverage> is the output of measure_exercised_rows.py --list and <drivers> that of list_wire_drivers.tcl. The reasons, in order:
no driver       no block output leads to the source wire of the row on this part
test pins       only outputs that the library primitive does not have lead to it
zero in tables  a lock or filter table position that is 0 for every multiplier in the functions that Vivado ships
not written     a clock manager register position without an attribute, which stays clear in every design
out of range    a counter position above the largest legal divider, or the bypass of a feedback counter
not on part     the block, pad function or licence option does not exist here
master only     the P site of a pair is always the master of a wide serializer. Vivado moves a pair that asks for the opposite
same elsewhere  a mirrored tile type has the same feature at the same positions, and there a design reached it
replaced        the upstream row is wrong, and a row of field_supplement.py that a design reached takes its place
selection only  forced routes confirm the positions that select the source, but no accepted design uses it
"""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re

from account_set_positions import tables
from check_clock_counters import tables_of
from check_routes import PIP
from field_supplement import add_columns, borrow, extend
from slicem_wide_ram import json_text
from verify_upstream_update import database
import xc7target

NOT_WRITTEN = re.compile(r"_RESERVED\[|_MX\[|POWER_REG|PLLE2_ADV\.\w+_FRAC|MMCME2_ADV\.CLKOUT[1-4]_CLKOUT2_FRAC")
# Fine phase, output cascade, spread spectrum and the interpolator do write these; see check_clock_counters.py.
WRITTEN = re.compile(r"MMCME2_ADV\.(CLKFBOUT|CLKOUT\d)_CLKOUT2_MX\[0\]|MMCME2_ADV\.CLKOUT[24]_CLKOUT2_MX\[1\]|MMCME2_ADV\.POWER_REG\w*\[(0|3|4|7|8|11|12|15)\]")
REPLACED = {"SLICEM_X0.DOUTMUX.MC31": "SLICEM_X0.DOUTMUX.SHIFT_OUT"}
OUT_OF_RANGE = re.compile(r"PLLE2_ADV\.DIVCLK_DIVCLK_(HIGH|LOW)_TIME\[5\]|CLKFBOUT_CLKOUT2_NO_COUNT")


def mirrors(kind):
    """Tile types with the same contents: left and right, and the byte group variants of the I/O tiles."""
    base = re.sub(r"_TBYTE\w+$|_SING$", "", kind)
    names = {base} | ({base + end for end in ("_TBYTESRC", "_TBYTETERM")} if "IOI3" in kind else set())
    for left, right in (("LIO", "RIO"), ("_L_", "_R_"), ("_L", "_R")):
        names |= {name.replace(left, right) for name in names} | {name.replace(right, left) for name in names}
    return names - {kind}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("coverage", type=Path)
    parser.add_argument("drivers", type=Path)
    parser.add_argument("--forced", type=Path, nargs="*", default=[], help="folders of force_routes.tcl that check_routes.py --bare accepted")
    parser.add_argument("--vivado", type=Path, required=True)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    family = xc7target.family()
    grid = json.loads(database(args.repository, args.revision, f"{xc7target.fabric(args.openxc7)}/tilegrid.json", family))
    kinds = {t["type"] for t in grid.values()} | {a["alias"]["type"] for t in grid.values() for a in t["bits"].values() if "alias" in a}
    rows = tables(args.repository, args.revision, kinds, family)
    if family != "artix7":
        borrow(rows, tables(args.repository, args.revision, kinds | {"MONITOR_BOT"}, "artix7"))
    add_columns(grid)
    extend(rows)
    token = {(kind, name.split(".", 1)[1]): (frozenset(wanted), frozenset(clear)) for kind, blocks in rows.items() for name, wanted, clear in blocks.get("CLB_IO_CLK", ())}
    drivers = defaultdict(set)
    for line in args.drivers.read_text().splitlines():
        wire, _, pins = line.split("\t")
        tile, name = wire.split("/")
        drivers[grid[tile]["type"], name] |= {pin.split("/")[1] for pin in pins.split()}
    library = args.vivado / "data/verilog/src/unisims/PS7.v"
    ports = set(re.findall(r"\b(\w+)\b", library.read_text())) if library.exists() else set()
    shipped, always = tables_of(args.vivado), {}
    for primitive, (lock, low, high) in shipped.items():
        ones = lambda table: {i for i in range(40) if any(value >> i & 1 for value in table)}
        always[primitive] = {"LKTABLE": ones(lock), "TABLE": ones(low + high)}
    forced = set()
    for folder in args.forced:
        for tile, source, _, target in PIP.findall((folder / "reference-pips.tsv").read_text()):
            forced.add((grid[tile]["type"], f"{target}.{source}"))
    coverage = json.loads(args.coverage.read_text())
    # The two interconnect tiles name their wires differently: LOGIC_OUTS_L15 and LOGIC_OUTS15.
    plain = lambda name: re.sub(r"_L(?=\d)", "", name)
    token = {(kind, plain(name)): value for (kind, name), value in token.items()} | token
    remaining = {(key.split()[0], row.split(".", 1)[1]) for key, names in coverage["remaining"].items() for row in names}
    remaining_plain = {(kind, plain(name)) for kind, name in remaining}
    signals = {name for kind, name in drivers}

    def reason(kind, name):
        source = name.split(".")[-1].removesuffix("_ACTIVE")
        if (kind, source) in drivers and source in signals:
            pins = drivers[kind, source]
            if not pins:
                return "no driver"
            if not pins & ports:
                return "test pins"
        found = re.fullmatch(r"(MMCME2_ADV|PLLE2_ADV)\.(LKTABLE|TABLE)\[(\d+)\]", name)
        if found and int(found[3]) not in always[found[1]][found[2]]:
            return "zero in tables"
        if NOT_WRITTEN.search(name) and not WRITTEN.search(name):
            return "not written"
        if OUT_OF_RANGE.search(name):
            return "out of range"
        if "DCI" in name or name == "STARTUP.PROG_USR" or kind == "LIOB33" and "XADC" in name:
            return "not on part"
        if re.search(r"_Y0\.(ISERDES\.MODE|OSERDES\.SERDES_MODE)\.SLAVE", name):
            return "master only"
        if name in REPLACED and (kind, REPLACED[name]) in token and (kind, REPLACED[name]) not in remaining:
            return "replaced"
        if any((other, plain(name)) in token and token[other, plain(name)] == token[kind, name] and (other, plain(name)) not in remaining_plain for other in mirrors(kind)):
            return "same elsewhere"
        return "selection only" if (kind, name) in forced else "open"

    result = defaultdict(list)
    for kind, name in sorted(remaining):
        result[reason(kind, name)].append(f"{kind}.{name}")
    print(json_text({"part": coverage["part"], "rows": coverage["rows"], "exercised": coverage["exercised"], "confirmed_by_structure": coverage["confirmed_by_structure"],
                     "unreached": len(remaining), "reasons": {key: len(value) for key, value in sorted(result.items())}, "rows_by_reason": dict(sorted(result.items()))}), end="")


if __name__ == "__main__":
    main()
