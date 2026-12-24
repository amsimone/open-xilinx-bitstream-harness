#!/usr/bin/env python3
"""Fit and test small wire delay models: the delay of a route is the sum of one constant per kind of wire that it drives.

fit <routes.tsv> <model.json> [--measured <measurements.json>] [--on-vivado]: from Vivado's slow corner delays, or from a measured
chip. With --on-vivado the model scales Vivado's slow and fast delays and the constants only correct them.
predict <routes.tsv> <predictions.json> <model.json>...: write the predicted change against the original route, before measuring.
compare <predictions.json> <measurements.json>
"""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

import numpy

from patch_routes import directed, read_routes


def kinds(pips):
    """How often a route drives each kind of wire. The slice output and the last wire are the same in all routes of a net."""
    result = Counter()
    for tile, _, target in directed(pips):
        if not tile.startswith("CLB"):
            wire = re.sub(r"_L(?=\d|$)", "", target)
            # Direction and length, such as NN6, else the name without its number.
            result[(re.match(r"[NSEW][NSEWLR]\d", wire) or re.match(r"[A-Z]+(_[A-Z]+)*", wire))[0]] += 1
    return result


def changes(routes):
    """[(variant, oscillator, change of each wire count, change of Vivado's four delays)] against the original route."""
    original = {i: (kinds(pips), delays) for i, (delays, pips) in routes[-1].items()}
    for variant in sorted(set(routes) - {-1}):
        for i, (delays, pips) in sorted(routes[variant].items()):
            count = kinds(pips)
            count.subtract(original[i][0])
            delta = [a - b for a, b in zip(delays, original[i][1])]
            # In units of 100 ps, so that the pull to zero in fit() hardly touches them.
            yield variant, i, dict(count) | {"vivado slow / 100": delta[0] / 100, "vivado fast / 100": delta[3] / 100}, delta


def measured_changes(data):
    """{(variant, oscillator): change of the wire delay in ps}: half the change of the period."""
    base = numpy.mean([entry["periods"] for entry in data["base"]], axis=0)
    return {(int(variant), i): 500 * (value - base[i]) for variant, entry in data["variants"].items() for i, value in enumerate(entry["periods"])}


def fit(rows, values, on_vivado):
    names = sorted({name for count in rows for name, n in count.items() if n and (on_vivado or not name.startswith("vivado"))})
    matrix = numpy.array([[count.get(name, 0) for name in names] for count in rows], float)
    # A weak pull to zero settles wires that hardly occur.
    weights = numpy.linalg.solve(matrix.T @ matrix + 3 * numpy.eye(len(names)), matrix.T @ numpy.array(values, float))
    return {name: round(float(w), 2) for name, w in zip(names, weights)}


def report(name, predicted, truth):
    predicted, truth = numpy.array(predicted), numpy.array(truth)
    scale = float(predicted @ truth / (predicted @ predicted))
    error = truth - scale * predicted
    print(f"{name}: correlation {numpy.corrcoef(predicted, truth)[0, 1]:.4f}, chip / prediction {scale:.3f}, error after this one scale: median {numpy.median(abs(error)):.1f} ps, 95% under {numpy.quantile(abs(error), 0.95):.1f} ps; error without scale: median {numpy.median(abs(truth - predicted)):.1f} ps")
    return {"correlation": float(numpy.corrcoef(predicted, truth)[0, 1]), "scale": scale, "median_error_ps": float(numpy.median(abs(error))), "p95_error_ps": float(numpy.quantile(abs(error), 0.95)), "median_error_unscaled_ps": float(numpy.median(abs(truth - predicted)))}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["fit", "predict", "compare"])
    parser.add_argument("files", type=Path, nargs="+")
    parser.add_argument("--measured", type=Path)
    parser.add_argument("--on-vivado", action="store_true")
    args = parser.parse_args()
    if args.command == "fit":
        table = list(changes(read_routes(args.files[0])))
        truth = measured_changes(json.loads(args.measured.read_text())) if args.measured else None
        table = [row for row in table if truth is None or row[:2] in truth]
        weights = fit([row[2] for row in table], [truth[row[:2]] if truth else row[3][0] for row in table], args.on_vivado)
        args.files[1].write_text(json.dumps({"source": "chip" if truth else "Vivado slow corner, maximum", "routes": len(table), "picoseconds": weights}, indent=1) + "\n")
        print(len(table), "routes", weights)
    elif args.command == "predict":
        table, models = list(changes(read_routes(args.files[0]))), {path.stem: json.loads(path.read_text())["picoseconds"] for path in args.files[2:]}
        result = [{"variant": v, "oscillator": i, "vivado_slow": d[0], "vivado_fast": d[3]} | {name: round(sum(w.get(kind, 0) * n for kind, n in count.items()), 1) for name, w in models.items()} for v, i, count, d in table]
        text = json.dumps(result, indent=0) + "\n"
        args.files[1].write_text(text)
        print(len(result), "predictions, sha256", hashlib.sha256(text.encode()).hexdigest())
    else:
        table, truth = json.loads(args.files[0].read_text()), measured_changes(json.loads(args.files[1].read_text()))
        table = [row for row in table if (row["variant"], row["oscillator"]) in truth]
        inside = sum(row["vivado_fast"] <= truth[row["variant"], row["oscillator"]] <= row["vivado_slow"] for row in table)
        print(f"{100 * inside / len(table):.1f}% lie between Vivado's fast minimum and slow maximum")
        values = [truth[row["variant"], row["oscillator"]] for row in table]
        print(f"{len(table)} routes, change on the chip {min(values):.0f} to {max(values):.0f} ps")
        for name in table[0]:
            if name not in ("variant", "oscillator"):
                report(name, [row[name] for row in table], values)


if __name__ == "__main__":
    main()
