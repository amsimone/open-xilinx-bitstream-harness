#!/usr/bin/env python3
"""Turn a decode_tile_variant.py comparison of two designs into a run directory that record_io_standard_sweep.py reads.

Usage: variant_pair_to_run.py <report.json> <run dir> <property> <base value> <base.bit> <variant value> <variant.bit>
       <cells file of the instances whose setting differs>
"""
import json
import os
import sys
from pathlib import Path

report_path, run, prop, base_value, base_bit, value, variant_bit, cells = sys.argv[1:9]
report = json.loads(Path(report_path).read_text())
run = Path(run)
run.mkdir(parents=True, exist_ok=True)
with (run / "settings.tsv").open("w") as out:
    out.write("case\tcell\tproperty\tvalue\n")
    for line in Path(cells).read_text().splitlines():
        site = line.split()[1]
        out.write(f"base\t{site}\t{prop}\t{base_value}\nvariant\t{site}\t{prop}\t{value}\n")
for name, bit in (("base", base_bit), ("variant", variant_bit)):
    target = run / f"{name}.bit"
    if not target.is_symlink():
        target.symlink_to(os.path.relpath(Path(bit).resolve(), run))
decoded = {position: ["variant"] for position in report["decoded"]}
(run / "decoded.json").write_text(json.dumps(
    {"cases": 1, "decoded_positions": len(decoded), "outside_windows": 0,
     "failed_cases": [] if report["consistent"] else ["variant"], "decoded": decoded, "groups": report["types"]},
    indent=1, sort_keys=True) + "\n")
print(run, len(decoded), "consistent" if report["consistent"] else "INCONSISTENT")
