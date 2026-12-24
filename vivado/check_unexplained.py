#!/usr/bin/env python3
"""List the set positions of any Vivado bitstream that neither the database nor the supplement explains (XC7_PART).

For designs that did not come from the generators, such as those of build_ip_design.tcl: no choices.json is needed. This says
that every position has a row, not that the row has the right name. Pad positions can need the pad rules of
verify_supplement.py; they are listed apart, by tile type.
"""

import argparse
from collections import Counter
import json
from pathlib import Path

from account_set_positions import account, tables
from field_supplement import add_columns, borrow, extend
from slicem_wide_ram import digest, json_text, read_stream
from verify_upstream_update import database
import xc7target


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("designs", type=Path, nargs="+", help="folders with reference.bit")
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    family, layout = xc7target.family(), xc7target.part_yaml(args.openxc7)
    grid = json.loads(database(args.repository, args.revision, f"{xc7target.fabric(args.openxc7)}/tilegrid.json", family))
    kinds = {t["type"] for t in grid.values()} | {a["alias"]["type"] for t in grid.values() for a in t["bits"].values() if "alias" in a}
    rows = tables(args.repository, args.revision, kinds, family)
    if family != "artix7":
        borrow(rows, tables(args.repository, args.revision, kinds | {"MONITOR_BOT"}, "artix7"))
    add_columns(grid)
    extend(rows)
    report = {}
    for folder in args.designs:
        total, residual, owners = account(read_stream(args.openxc7, layout, folder / "reference.bit"), grid, rows)
        named = Counter(f"{owners[spot][0][1]}.{owners[spot][0][3]}_{owners[spot][0][4]}" if owners[spot] else f"{spot[0]:08x}_{spot[1]}" for spot in residual)
        cells = Counter(line.split("\t")[1] for line in (folder / "reference-cells.tsv").read_text().splitlines())
        report[folder.name] = {"bitstream_sha256": digest(folder / "reference.bit"), "cells": dict(sorted(cells.items())), "set_positions": total,
                               "unexplained": {key: count for key, count in sorted(named.items()) if "IOB33" not in key}, "unexplained_in_pads": {key: count for key, count in sorted(named.items()) if "IOB33" in key}}
    print(json_text({"part": xc7target.PART, "database_revision": args.revision, "designs": report}), end="")


if __name__ == "__main__":
    main()
