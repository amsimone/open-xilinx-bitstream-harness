#!/usr/bin/env python3
"""Decode a sweep whose cases each change one attribute (or one group of port settings) from the base image.

Every position that differs from base.bit in a case is attributed to that case's attribute. A position that
changes under two different attributes is reported as shared, not attributed. Cases Vivado rejected
(rejected.tsv) are skipped. Cases named heldout* combine settings of single cases; each is predicted as the base
image XOR every matching single case's change, and must match exactly. Writes decoded.json: per position, the attribute and the values that set or clear it.
"""

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from slicem_wide_ram import read_stream  # noqa: E402
import xc7target  # noqa: E402

PART = "xc7a35tcpg236-1"


def name(coord):
    frame, word, bit = coord
    return f"{frame}_{word:03d}_{bit:02d}"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run", type=Path)
    parser.add_argument("--group", choices=("property", "case"), default="property",
                        help="attribute key: the case's cell and property, or the case name minus its last field")
    parser.add_argument("--toolchain", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    part = xc7target.database(args.toolchain) / PART / "part.yaml"
    with (args.run / "settings.tsv").open() as source:
        rows = list(csv.DictReader(source, delimiter="\t"))
    rejected = set()
    if (args.run / "rejected.tsv").exists():
        with (args.run / "rejected.tsv").open() as source:
            rejected = {line.split("\t")[0] for line in source}
    settings = defaultdict(list)
    for row in rows:
        settings[row["case"]].append({k: v for k, v in row.items() if k != "case"})
    base = set(map(name, read_stream(args.toolchain, part, args.run / "base.bit")))
    attribute_of, changes, skipped = {}, defaultdict(lambda: defaultdict(list)), []
    single = {}
    heldout = {}
    for case, entries in settings.items():
        path = args.run / f"{case}.bit"
        if case.startswith("heldout"):
            if case not in rejected and path.exists():
                heldout[case] = entries
            continue
        if case == "base" or case in rejected or not path.exists():
            if case != "base":
                skipped.append(case)
            continue
        if args.group == "property":
            keys = {f"{e['cell']}.{e['property']}" for e in entries}
            if len(keys) != 1:
                raise ValueError(f"{case} changes more than one attribute")
            key = keys.pop()
        else:
            key = case.rsplit("-", 1)[0]
        label = ",".join(f"{e.get('property')}={e['value']}" for e in entries)
        delta = set(map(name, read_stream(args.toolchain, part, path))) ^ base
        if args.group == "property":
            entry = entries[0]
            single[entry["cell"], entry["property"], entry["value"]] = delta
        for position in delta:
            changes[position][key].append(label)
    checks = {}
    for case, entries in heldout.items():
        predicted = set(base)
        missing = [e for e in entries if (e["cell"], e["property"], e["value"]) not in single]
        for e in entries:
            predicted ^= single.get((e["cell"], e["property"], e["value"]), set())
        observed = set(map(name, read_stream(args.toolchain, part, args.run / f"{case}.bit")))
        checks[case] = {"settings": len(entries), "without_single_case": len(missing),
                        "mismatches": sorted(predicted ^ observed)}
    decoded, shared = {}, {}
    for position, by_key in sorted(changes.items()):
        if len(by_key) == 1:
            key, labels = next(iter(by_key.items()))
            decoded[position] = {"attribute": key, "in_base": position in base, "changed_by": sorted(labels)}
        else:
            shared[position] = {key: sorted(labels) for key, labels in by_key.items()}
    report = {"cases": len(settings) - 1, "heldout": checks, "skipped_cases": sorted(skipped), "decoded_positions": len(decoded),
              "shared_positions": len(shared), "decoded": decoded, "shared": shared}
    (args.run / "decoded.json").write_text(json.dumps(report, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k not in ("decoded", "shared", "skipped_cases", "heldout")}
                     | {"heldout_mismatches": {c: len(v["mismatches"]) for c, v in checks.items()}}
                     | {"skipped": len(skipped)}))


if __name__ == "__main__":
    main()
