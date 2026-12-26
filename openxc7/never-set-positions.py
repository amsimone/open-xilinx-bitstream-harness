#!/usr/bin/env python3
"""Count the device positions that no ordinary routed design sets, kept apart from the evidence coverage.

This is a statement about routers that only route to loads, not about the hardware: forced routes that end
without a load (vivado/SaturateRouting.java, definitions record basys3-interconnect-switches.json) set
318,854 of these 363,748 positions in Vivado bitstreams. No replay and none of 283 public xc7a35t designs set any.

The class counted is INT switch choices that drive a mux output whose node reaches no site pin
(vivado/DumpDeadImux.java for IMUX wires; vivado/DumpDeadIntMux.java also covers FAN_ALT, BYP_ALT, GFAN, CLK and
CTRL outputs and follows bounce wires inside INT tiles; both from RapidWright's device model). A router only routes to sinks, so neither Vivado
nor nextpnr ever takes such a choice. A position counts here only if every Project X-Ray INT feature that sets
it drives a dead output. The report also states how many of those positions any replay has set, which must be
zero for the class to hold.

Usage: never-set-positions.py <device-positions.tsv.gz> <dead-imux.tsv.gz> [--output never-set.json] [--positions never-set.tsv.gz]

--positions writes every never-set position as frame (hex), word and bit, one per line.
"""

import argparse
import collections
import gzip
import json
import os
import re
from pathlib import Path

DB = Path(os.environ.get("PRJXRAY_DB", Path.home() / "openxc7/share/prjxray-db"))
DB = DB / "artix7" if (DB / "artix7").is_dir() else DB


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("dead_imux", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--positions", type=Path, help="write the positions, one frame/word/bit line each")
    args = parser.parse_args()

    dead = collections.defaultdict(set)
    beside = {}
    with gzip.open(args.dead_imux, "rt") as source:
        for line in source:
            tile, wire, *rest = line.rstrip("\n").split("\t")
            neighbour = rest[0] if rest else "-"
            dead[tile].add(wire)
            beside[tile, wire] = neighbour

    rows = {}
    with gzip.open(args.ledger, "rt") as source:
        header = source.readline().rstrip("\n").split("\t")
        column = {name: index for index, name in enumerate(header)}
        for line in source:
            field = line.rstrip("\n").split("\t")
            evidence = int(field[column["vivado_corroborated"]], 16) | int(field[column["controlled"]], 16)
            rows[int(field[column["frame"]], 16), int(field[column["word"]])] = (
                int(field[column["xray_candidate"]], 16), evidence)

    segbits = {}
    live, dead_bits = set(), {}
    for name, tile in json.loads((DB / "xc7a50t/tilegrid.json").read_text()).items():
        tile_type = tile["type"]
        if tile_type not in ("INT_L", "INT_R"):
            continue
        if tile_type not in segbits:
            segbits[tile_type] = []
            for line in (DB / f"segbits_{tile_type.lower()}.db").read_text().splitlines():
                feature, *bits = line.split()
                segbits[tile_type].append((feature.split(".", 1)[1],
                                           [tuple(map(int, b.split("_"))) for b in bits if not b.startswith("!")]))
        window = tile["bits"]["CLB_IO_CLK"]
        base, offset = int(window["baseaddr"], 16), window["offset"]
        x = int(re.search(r"_X(\d+)Y", name).group(1))
        for feature, bits in segbits[tile_type]:
            dst = feature.split(".")[0]
            for minor, bit in bits:
                position = (base + minor, offset + bit // 32, bit % 32)
                if dst in dead[name]:
                    dead_bits[position] = (x, beside[name, dst])
                else:
                    live.add(position)

    only = {position: where for position, where in dead_bits.items() if position not in live}
    by_column, by_neighbour = collections.Counter(), collections.Counter()
    candidates = set_by_replay = 0
    for (frame, word, bit), (x, neighbour) in only.items():
        candidate, evidence = rows.get((frame, word), (0, 0))
        candidates += candidate >> bit & 1
        set_by_replay += evidence >> bit & 1
        by_column[x] += 1
        by_neighbour[neighbour] += 1
    report = {
        "class": "INT choices driving a mux output (IMUX, or with DumpDeadIntMux also FAN_ALT, BYP_ALT, GFAN, CLK, CTRL) whose node reaches no site pin (RapidWright device model)",
        "dead_wires": sum(len(wires) for wires in dead.values()),
        "never_set_positions": len(only),
        "of_which_xray_candidates": candidates,
        "of_which_set_by_any_replay": set_by_replay,
        "by_int_column": dict(sorted(by_column.items())),
        "by_neighbour_tile_type": dict(by_neighbour.most_common()),
    }
    if args.positions:
        with gzip.open(args.positions, "wt") as listing:
            for frame, word, bit in sorted(only):
                listing.write(f"{frame:08x}\t{word}\t{bit}\n")
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(text)
    print(text, end="")
    if set_by_replay:
        raise SystemExit(f"{set_by_replay} positions of the never-set class were set by a replay")


if __name__ == "__main__":
    main()
