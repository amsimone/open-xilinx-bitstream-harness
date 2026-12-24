#!/usr/bin/env python3
"""List the pips of a part that have no row and that no design has routed, so nothing shows whether they are stored (XC7_PART).

<pips> is the output of list_pips.tcl. The database calls many pips fixed ("always") without evidence: the switches of the
PHY_CONTROL sync line were such a case. A pip that some design routes is safe, because an unexplained position would have shown.
"""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from account_set_positions import tables
from check_routes import PIP, pip_rows
from field_supplement import ROWS, add_columns, borrow, extend
from slicem_wide_ram import json_text
from verify_upstream_update import database
import xc7target


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("pips", type=Path)
    parser.add_argument("designs", type=Path, nargs="+")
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
    extend(rows)
    known = {(kind, *pair) for kind, table in pip_rows(rows).items() for pair in table} | {("CMT", *name.split(".")) for name in ROWS["CMT_COLUMN"] if name.count(".") == 1}
    routed = set()
    for folder in args.designs:
        if (folder / "reference.bit").exists():
            for tile, source, both, target in PIP.findall((folder / "reference-pips.tsv").read_text()):
                if tile in grid:
                    routed |= {(grid[tile]["type"], target, source)} | ({(grid[tile]["type"], source, target)} if both else set())
    listed = {tuple(line.split()[:3]) for line in args.pips.read_text().splitlines() if line.split()[3] == "0"}
    result, sources = defaultdict(list), Counter((kind, target) for kind, target, _ in listed)
    for kind, target, source in sorted(listed - routed):
        alias = "CMT" if kind.startswith("CMT_TOP") else kind
        if (kind, target, source) not in known and (alias, target, source) not in known:
            result[kind].append(f"{target}.{source}" + ("" if sources[kind, target] == 1 else f" (one of {sources[kind, target]})"))
    print(json_text({"part": xc7target.PART, "pips": len(listed), "routed": len(listed & routed), "neither_routed_nor_defined": sum(map(len, result.values())), "by_tile_type": result}), end="")


if __name__ == "__main__":
    main()
