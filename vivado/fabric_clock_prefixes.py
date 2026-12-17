#!/usr/bin/env python3
"""Find candidate fabric paths to the source wire of a clock or reset selector."""

import argparse
from collections import defaultdict
import csv
from functools import cache
from heapq import heappop, heappush
from itertools import count, product
import json
from pathlib import Path

from prjxray.connections import WireInGrid
from prjxray.db import Database

from lut_bank import PART
import xc7target


def topology(root, kind):
    tiles = json.loads((root / f"tile_type_{kind}.json").read_text())
    fields = root / f"segbits_{kind.lower()}.db"
    named = {line.split()[0] for line in fields.read_text().splitlines()} if fields.exists() else set()
    fixed = root / f"ppips_{kind.lower()}.db"
    if fixed.exists():
        named.update(line.split()[0] for line in fixed.read_text().splitlines() if line.endswith(" always"))
    edges = defaultdict(list)
    for pip in tiles["pips"].values():
        source, sink = pip["src_wire"], pip["dst_wire"]
        if f"{kind}.{sink}.{source}" in named:
            edges[source].append(sink)
        if pip["is_directional"] == "0" and f"{kind}.{source}.{sink}" in named:
            edges[sink].append(source)
    return edges


def adjacent_wires(connections):
    reverse = defaultdict(list)
    for (kind, wire), entries in connections.potential_connections.items():
        for (dx, dy), other_kind, other_wire in entries:
            reverse[other_kind, other_wire].append(((-dx, -dy), kind, wire))
    for alias, entries in reverse.items():
        existing = connections.potential_connections.setdefault(alias, [])
        existing.extend(entry for entry in entries if entry not in existing)
    return connections.all_possible_connections_from


def physical_wire(grid, name):
    tile, wire = name.split("/")
    point = grid.loc_of_tilename(tile)
    return WireInGrid(tile, point.grid_x, point.grid_y, wire)


def path(grid, aliases, pips, start, finish, penalties):
    order = count()
    pending = [(0, next(order), start)]
    best = {start: (0, None)}
    while pending:
        cost, _, current = heappop(pending)
        if cost != best[current][0]:
            continue
        if current == finish:
            result = []
            while current is not None:
                result.append(current)
                current = best[current][1]
            return tuple(reversed(result))
        local = [connection.wire_b for connection in aliases(current)
                 if abs(start.grid_x - connection.wire_b.grid_x) <= 10
                 and abs(start.grid_y - connection.wire_b.grid_y) <= 12]
        kind = grid.gridinfo_at_tilename(current.tile).tile_type
        switches = [current._replace(wire=wire) for wire in pips(kind).get(current.wire, ())]
        for adjacent, step in [(wire, 0) for wire in local] + [(wire, 1) for wire in switches]:
            weight = cost + step * (1 + penalties.get((current, adjacent), 0))
            if weight <= 22 and (adjacent not in best or best[adjacent][0] > weight):
                best[adjacent] = (weight, current)
                heappush(pending, (weight, next(order), adjacent))
    return ()


def route_variants(grid, aliases, pips, start, end, attempts):
    penalties = defaultdict(int)
    seen = set()
    for _ in range(attempts):
        route = path(grid, aliases, pips, start, end, penalties)
        if not route or route in seen:
            break
        seen.add(route)
        yield route
        for before, after in zip(route, route[1:]):
            if before.tile == after.tile:
                penalties[before, after] += 3


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("output", type=Path, help="Candidate path table consumed by the Vivado route driver")
    parser.add_argument("--intermediate", action="store_true", help="Route through a designated fabric switch")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    root = xc7target.database(args.openxc7)
    database = Database(str(root), PART)
    grid = database.grid()
    aliases = adjacent_wires(database.connections())

    @cache
    def pips(kind):
        return topology(root, kind)

    starts = dict(line.split("\t") for line in (args.baseline / "fabric-starts.tsv").read_text().splitlines())
    table = "intermediate.tsv" if args.intermediate else "choices.tsv"
    if args.intermediate:
        ends = dict(line.split("\t") for line in (args.baseline / "fabric-tails.tsv").read_text().splitlines())
    with (args.baseline / table).open() as source:
        choices = list(csv.DictReader(source, delimiter="\t"))
    with args.output.open("x") as output:
        for choice in choices:
            net = choice["net"]
            start = physical_wire(grid, starts[net])
            end = physical_wire(grid, f"{choice['tile']}/{choice['source']}")
            if args.intermediate:
                outgoing = physical_wire(grid, f"{choice['tile']}/{choice['destination']}")
                tail = physical_wire(grid, ends[net])
                incoming_routes = route_variants(grid, aliases, pips, start, end, 6)
                outgoing_routes = route_variants(grid, aliases, pips, outgoing, tail, 6)
                candidates = (before + after for before, after in product(incoming_routes, outgoing_routes)
                              if not set(before).intersection(after))
            else:
                candidates = route_variants(grid, aliases, pips, start, end, 8)
            count_paths = 0
            for route in candidates:
                output.write(f"{net}\t" + " ".join(f"{wire.tile}/{wire.wire}" for wire in route) + "\n")
                count_paths += 1
            print(f"{net}: {count_paths} candidate paths from the recorded LUT output")


if __name__ == "__main__":
    main()
