#!/usr/bin/env python3
"""Turn the CARRY4 variant comparison of one part (run in the build directory) into a run directory that
record_io_standard_sweep.py reads: settings.tsv names the two variants, decoded.json the positions."""
import json, os, sys
part = sys.argv[1]
report = json.load(open(f"variant-{part}.json"))
run = f"part-{part}"
os.makedirs(run, exist_ok=True)
with open(f"{run}/settings.tsv", "w") as out:
    out.write("case\tcell\tproperty\tvalue\n")
    for variant, source in (("o5", "LUT6_2 O5"), ("ax", "flip-flop through the bypass input")):
        for line in open(f"{variant}-{part}-cells.txt"):
            out.write(f"{variant}\t{line.split()[0]}\tDI_SOURCE\t{source}\n")
for variant in ("o5", "ax"):
    target = f"{run}/{variant}.bit"
    if not os.path.lexists(target):
        os.symlink(f"../{variant}-{part}.bit", target)
decoded = {position: ["o5-vs-ax"] for position in report["decoded"]}
json.dump({"cases": 1, "decoded_positions": len(decoded), "outside_windows": 0,
           "failed_cases": [] if report["consistent"] else ["o5-vs-ax"], "decoded": decoded,
           "groups": report["types"]}, open(f"{run}/decoded.json", "w"), indent=1, sort_keys=True)
print(run, len(decoded), "consistent" if report["consistent"] else "INCONSISTENT")
