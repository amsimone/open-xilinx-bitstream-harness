#!/usr/bin/env python3
"""Compare refreshed BEL timing tables with the pinned Project X-Ray data."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

from prjxray_corrections import digest


def assignments(parser, path):
    parsed = parser.parse_sexpr_file(path)
    if [row for row in parsed[1:] if row[0] == "TIMESCALE"] != [["TIMESCALE", "1ns"]]:
        raise ValueError(f"Expected nanosecond timing records in {path}")
    table = defaultdict(set)
    for cell in parsed[1:]:
        if cell[0] != "CELL":
            continue
        variant = cell[1][1]
        if variant.startswith("DSP48E1_DSP48E1"):
            variant = variant.removeprefix("DSP48E1_")
        (_, instance) = cell[2]
        for section in cell[3:]:
            if section[0] == "TIMINGCHECK":
                rows = section[1:]
            elif section[0] == "DELAY" and section[1][0] == "ABSOLUTE":
                rows = section[1][1:]
            else:
                raise ValueError(f"Unsupported timing section for {instance}/{variant} in {path}")
            for kind, source, endpoint, *delays in rows:
                key = (instance, variant, kind, json.dumps(source), json.dumps(endpoint))
                values = tuple(tuple(float(value) if value else None for value in delay.split(":")) for (delay,) in delays)
                table[key].add(values)
    return table


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("nextpnr_source", type=Path)
    cli.add_argument("reference_directory", type=Path)
    cli.add_argument("refreshed_directory", type=Path)
    cli.add_argument("tiles", nargs="+")
    args = cli.parse_args()
    sys.path.insert(0, str(args.nextpnr_source / "xilinx/python"))
    import parse_sdf

    tiles = {}
    for tile in args.tiles:
        ref_path, new_path = (folder / f"{tile}.sdf" for folder in (args.reference_directory, args.refreshed_directory))
        previous, refreshed = (assignments(parse_sdf, path) for path in (ref_path, new_path))
        equal = Counter(key[2] for key in previous.keys() & refreshed.keys() if previous[key] == refreshed[key])
        tiles[tile] = {"reference_sha256": digest(ref_path), "refreshed_sha256": digest(new_path),
                       "reference_records": len(previous), "refreshed_records": len(refreshed),
                       "reference_only": len(previous.keys() - refreshed.keys()),
                       "refreshed_only": len(refreshed.keys() - previous.keys()),
                       "changed_values": sum(previous[key] != refreshed[key] for key in previous.keys() & refreshed.keys()),
                       "equal_by_kind": equal}
    print(json.dumps({"tiles": tiles}, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
