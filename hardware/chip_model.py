#!/usr/bin/env python3
"""A delay model of one real chip: Vivado's data, read from the database by net_model.py, corrected by measurements.

fit <model.json> --changes <folder>... --paths <folder>...     folders with routes.tsv or nets.tsv and paths.json, and measured.json
predict <model.json> <predictions.json> --changes ... --paths ...
compare <predictions.json> --changes ... --paths ...

A delay is a weighted sum of the slow delay, the fast delay and the RC part, a constant per kind of wire, and a constant per type of tile
that the wires cross. A path adds a constant per LUT, a small one per LUT input, and two per carry chain (its start and each CARRY4 behind).
"""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

import numpy

from delay_model import measured_changes
from net_model import Network, nets
from patch_routes import directed, read_routes

FREE = ("slow", "fast", "rc", "lut", "carry start", "carry step")  # not pulled to zero


class Features:
    def __init__(self, database, part):
        self.network, self.crossed = Network(database, part), {}

    def crossing(self, wire):
        """How many wires with resistance or capacitance each type of tile adds to a wire that a switch drives."""
        if wire not in self.crossed:
            grid, seen, stack, count = self.network.grid, {wire}, [wire], Counter()
            while stack:
                at = stack.pop()
                kind = grid[at[0]]["type"]
                if self.network.kind(kind)[0].get(at[1], (0, 0)) != (0, 0):
                    count[re.sub(r"_[LR]$", "", kind)] += 1
                for other in self.network.around(at):
                    if other not in seen:
                        seen.add(other)
                        stack.append(other)
            self.crossed[wire] = count
        return self.crossed[wire]

    def net(self, root, pips, sink):
        """Features of the way from the first wire of a net to one input pin. All other branches count as load."""
        delay = self.network.delays(root, pips)[sink]
        result = Counter({"slow": (delay[3] - delay[4]) / 20, "fast": (delay[0] - delay[4]) / 20, "rc": delay[4] / 20})
        parent = {}
        for tile, a, b, _ in pips:
            parent[tile, b] = tile, a
        wire = sink
        while wire in parent:
            tile, name = wire
            if re.match(r"INT_[LR]_X", tile):
                short = re.sub(r"_L(?=\d|$)", "", name)
                result["wire " + (re.match(r"[NSEW][NSEWLR]\d", short) or re.match(r"[A-Z]+(_[A-Z]+)*", short))[0]] += 1
                if not re.search("IMUX|BYP|FAN|CTRL", name):
                    for kind, n in self.crossing(wire).items():
                        result["cross " + kind] += n
            wire = parent[wire]
            if wire not in parent and wire != root:  # the wire before belongs to the same node under another name
                wire = next((w for w in self.same(wire) if w in parent or w == root), root)
        return result

    def same(self, wire):
        seen, stack = {wire}, [wire]
        while stack:
            for other in self.network.around(stack.pop()):
                if other not in seen:
                    seen.add(other)
                    stack.append(other)
        return seen


def changes(features, folder, measured=True):
    """(name, features, truth in ps) for every route against the original route of its oscillator."""
    routes, original = read_routes(folder / "routes.tsv"), {}

    def of(pips):
        split = directed(pips)
        sink = next((tile, b) for tile, a, b in split if tile.startswith("CLB") and "IMUX" in a)
        return features.net(split[0][:2], [(*pip, False) for pip in split], sink)
    truth = measured_changes(json.loads((folder / "measured.json").read_text())) if measured else None
    original = {i: of(pips) for i, (_, pips) in routes[-1].items()}
    for variant in sorted(set(routes) - {-1}):
        for i, (_, pips) in sorted(routes[variant].items()):
            if truth is None or (variant, i) in truth:
                count = of(pips)
                count.subtract(original[i])
                yield f"{folder.name} {variant} {i}", count, truth and truth[variant, i]


def paths(features, folder, measured=True):
    """(name, features, half the period in ps) for every ring."""
    rings, where, found = json.loads((folder / "paths.json").read_text()), {}, {}
    for i, cells in enumerate(rings):
        for k, cell in enumerate(cells):
            where[cell["pin"]] = i, k
    for _, pips, root, sinks in nets(folder / "nets.tsv"):
        for wire, pin, _ in sinks:
            if pin in where:
                found[where[pin]] = features.net(root, pips, wire)
    periods = json.loads((folder / "measured.json").read_text())["periods"] if measured else None
    for i, cells in enumerate(rings):
        total = Counter()
        for k, cell in enumerate(cells):
            total.update(found[i, k])
            total["lut"] += 1
            total[f"input A{cell['input']}"] += 1
            if cell["carry"]:
                total["carry start"] += 1
                total["carry step"] += cell["carry"] - 1
        yield f"{folder.name} ring {i}", total, periods and 500 * periods[i]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("fit", "predict", "compare"))
    parser.add_argument("files", type=Path, nargs="+")
    parser.add_argument("--changes", type=Path, nargs="*", default=[])
    parser.add_argument("--paths", type=Path, nargs="*", default=[])
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--part", required=True)
    parser.add_argument("--pull", type=float, default=1, help="strength of the pull of the small constants to zero")
    args = parser.parse_args()
    features, measured = Features(args.database, args.part), args.command != "predict"
    rows = [row for kind, folders in ((changes, args.changes), (paths, args.paths)) for folder in folders for row in kind(features, folder, measured)]
    if args.command == "fit":
        names = sorted({name for _, count, _ in rows for name, n in count.items() if n})
        matrix = numpy.array([[count[name] for name in names] for _, count, _ in rows], float)
        pull = numpy.diag([1e-6 if name in FREE else args.pull for name in names])
        weights = numpy.linalg.solve(matrix.T @ matrix + pull, matrix.T @ numpy.array([truth for *_, truth in rows]))
        args.files[0].write_text(json.dumps(dict(zip(names, map(float, weights))), indent=1) + "\n")
        result = {name: float(value) for (name, *_), value in zip(rows, matrix @ weights)}
        print(len(rows), "measurements,", len(names), "constants,", {name: round(float(w), 2) for name, w in zip(names, weights) if name in FREE or name.startswith("input")})
    elif args.command == "predict":
        model = json.loads(args.files[0].read_text())
        text = json.dumps({name: round(sum(model.get(k, 0) * n for k, n in count.items()), 2) for name, count, _ in rows}) + "\n"
        args.files[1].write_text(text)
        print(len(rows), "predictions, sha256", hashlib.sha256(text.encode()).hexdigest())
        return
    else:
        result = json.loads(args.files[0].read_text())
    for group, test in (("changes of a route", lambda name: "ring" not in name), ("complete paths", lambda name: "ring" in name)):
        chosen = [(result[name] - truth, truth) for name, _, truth in rows if test(name)]
        if chosen:
            error, size = numpy.array(chosen).T
            print(f"{group}: {len(chosen)}, error median {numpy.median(abs(error)):.1f} ps, 95% under {numpy.quantile(abs(error), 0.95):.1f}, largest {abs(error).max():.1f}, mean {error.mean():+.1f}" + (f"; relative median {100 * numpy.median(abs(error) / size):.2f}%, 95% {100 * numpy.quantile(abs(error) / size, 0.95):.2f}%" if "ring" in rows[-1][0] and group == "complete paths" else ""))


if __name__ == "__main__":
    main()
