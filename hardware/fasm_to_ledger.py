#!/usr/bin/env python3
"""Resolve the FASM of a placed and routed design to frame positions, for xc7-bitstream assemble (part in XC7_PART).

The rows are those of the pinned database with the corrections and additions of vivado/field_supplement.py. A feature must have a
row or be listed as fixed wiring in the database, else nothing is written.
"""

import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / "vivado"))
from account_set_positions import tables
from field_supplement import add_columns, extend
from verify_upstream_update import database
import xc7target

LINE = re.compile(r"([\w.]+)(?:\[(\d+)(?::(\d+))?\])?(?:\s*=\s*(?:(\d+)'([bhd])([0-9a-fA-F_]+)|(\d+)))?$")


def enabled(text):
    """(feature, index or None) of each single feature that the FASM sets to 1."""
    for number, line in enumerate(text.splitlines(), 1):
        line = re.sub(r"\{.*?\}|#.*", "", line).strip()
        if not line:
            continue
        match = LINE.match(line)
        if not match:
            raise ValueError(f"line {number}: {line}")
        name, high, low, _, base, digits, plain = match.groups()
        value = int(digits.replace("_", ""), {"b": 2, "h": 16, "d": 10}[base]) if digits else int(plain) if plain else 1
        if high is None:
            if value:
                yield name, None
        else:
            low = int(low if low is not None else high)
            yield from ((name, low + i) for i in range(int(high) - low + 1) if value >> i & 1)


class Rows:
    def __init__(self, repository, revision, openxc7):
        self.read = lambda name: database(repository, revision, name)
        self.grid = json.loads(self.read(f"{xc7target.fabric(openxc7)}/tilegrid.json"))
        kinds = {tile["type"] for tile in self.grid.values()} | {area["alias"]["type"] for tile in self.grid.values() for area in tile["bits"].values() if "alias" in area}
        rows = tables(repository, revision, kinds)
        add_columns(self.grid)
        extend(rows)
        self.rows = {kind: {block: {re.sub(r"\[0*(\d+)\]", r"[\1]", name.split(".", 1)[1]): row for name, *row in table} for block, table in blocks.items()} for kind, blocks in rows.items()}
        self.fixed = {}

    def wiring(self, kind):
        if kind not in self.fixed:
            try:
                text = self.read(f"ppips_{kind.lower()}.db")
            except Exception:
                text = ""
            self.fixed[kind] = {line.split()[0].split(".", 1)[1]: line.split()[1] for line in text.splitlines() if line.strip()}
        return self.fixed[kind]

    def positions(self, tile, feature):
        """{(frame, bit): value} of one feature, or None for fixed wiring."""
        own = self.grid[tile]["type"]
        for block, area in self.grid[tile]["bits"].items():
            alias = area.get("alias")
            kind, shift = (alias["type"], alias["start_offset"] * 32) if alias else (own, 0)
            row = self.rows[kind].get(block, {}).get(feature)
            if row:
                result = {}
                for value, tokens in ((1, row[0]), (0, row[1])):
                    for minor, bit in tokens:
                        if not 0 <= bit - shift < area["words"] * 32 or minor >= area["frames"]:
                            raise ValueError(f"{tile}.{feature} lies outside its tile")
                        result[int(area["baseaddr"], 16) + minor, area["offset"] * 32 + bit - shift] = value
                return result
            if feature in self.wiring(kind):
                return None
        if feature in self.wiring(own):
            return None
        raise KeyError(f"{tile}.{feature} has no row")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("fasm", type=Path)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    rows, lines, unknown = Rows(args.repository, args.revision, args.openxc7), ["feature\tindex\torigin\ttile_type\txray_status\tframe_bits"], []
    for name, index in enabled(args.fasm.read_text()):
        tile, feature = name.split(".", 1)
        try:
            found = rows.positions(tile, feature if index is None else f"{feature}[{index}]")
            if found is None and index is None or found:
                bits = ";".join(f"{frame:08x}_{bit // 32}_{bit % 32}={value}" for (frame, bit), value in sorted((found or {}).items()))
                lines.append(f"{name}\t{index or 0}\tfasm\t{rows.grid[tile]['type']}\t{'bit_mapping' if bits else 'no_direct_bits'}\t{bits}")
        except KeyError as error:
            unknown.append(str(error))
    if unknown:
        raise SystemExit("\n".join(sorted(set(unknown))[:40] + [f"{len(unknown)} features have no row, nothing written"]))
    args.ledger.write_text("\n".join(lines) + "\n")
    print(f"{len(lines) - 1} features, {sum(line.endswith(chr(9)) for line in lines)} of them fixed wiring")


if __name__ == "__main__":
    main()
