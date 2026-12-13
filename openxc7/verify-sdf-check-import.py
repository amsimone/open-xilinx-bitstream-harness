#!/usr/bin/env python3
"""Verify that nextpnr imports the standalone checks in Project X-Ray timing data."""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys


def source_checks(parser, path, scale):
    checks = Counter()
    for cell in parser.parse_sexpr_file(path)[1:]:
        if cell[0] != "CELL":
            continue
        for block in cell[3:]:
            if block[0] != "TIMINGCHECK":
                continue
            for row in block[1:]:
                if row[0] not in ("SETUP", "HOLD"):
                    continue
                kind, port, clock_edge, (delay,) = row
                if not isinstance(port, str) or not isinstance(clock_edge, list) or clock_edge[0] != "posedge":
                    raise ValueError(f"Expected an unconditioned positive-edge check in {path}")
                _, clock = clock_edge
                low, _, high = delay.split(":")
                checks[cell[1][1], cell[2][1], kind, port, clock, int(float(low) * scale), int(float(high) * scale)] += 1
    return checks


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("nextpnr_source", type=Path)
    cli.add_argument("timing_directory", type=Path)
    args = cli.parse_args()
    sys.path.insert(0, str(args.nextpnr_source / "xilinx/python"))
    import constid
    import nextpnr_structs
    import parse_sdf

    totals = {}
    for path in sorted(args.timing_directory.glob("*.sdf")):
        expected = source_checks(parse_sdf, path, nextpnr_structs.del_scale)
        tile = nextpnr_structs.NextpnrTileCellTiming.from_sdf(path.stem, parse_sdf.parse_sdf_file(path))
        names = constid.constids
        checks = Counter((names[variant.variant_name], names[instance.inst_name],
                          check.chktype.name.removeprefix("TIMING_CHECK_"), names[check.sig_port],
                          names[check.clock_port], check.min_value, check.max_value)
                         for instance in tile.instances for variant in instance.variants for check in variant.checks
                         if check.chktype.name in ("TIMING_CHECK_SETUP", "TIMING_CHECK_HOLD"))
        if checks != expected:
            raise ValueError(f"The imported checks differ in {path.name}: {sum((expected - checks).values())} missing")
        if expected:
            totals[path.stem] = {kind: sum(count for key, count in expected.items() if key[2] == kind)
                                 for kind in ("SETUP", "HOLD")}
    if not totals:
        raise ValueError(f"No standalone timing checks found in {args.timing_directory}")
    print(json.dumps({"tiles": totals, "files_with_checks": len(totals),
                      "standalone_checks": sum(sum(counts.values()) for counts in totals.values())},
                     sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
