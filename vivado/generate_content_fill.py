#!/usr/bin/env python3
"""Fill every look-up table and block RAM of a part (XC7_PART) with random contents: <run> <repository> <revision> [--seed n].

Two designs, contents-<seed> and contents-<seed>-inverse. The second holds the complement of the first, so every content position is
predicted set in one and clear in the other. Build each folder with content_fill.tcl and compare with check_contents.py check or
collect_position_evidence.py --contents. contents.json and place.tsv exist before the bitstreams. All pins are tied high or open, so
almost nothing is routed.
"""

import argparse
import json
from pathlib import Path
import random
import re

from check_contents import LOCK
from generate_reach_probes import missing
from slicem_wide_ram import digest, json_text
from verify_upstream_update import database
import xc7target


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=Path)
    parser.add_argument("repository", type=Path)
    parser.add_argument("revision")
    parser.add_argument("--fabric", help="folder of the tilegrid, such as xc7z020")
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    grid = json.loads(database(args.repository, args.revision, f"{args.fabric}/tilegrid.json", xc7target.family()))
    chance, cells, place = random.Random(f"content-fill {xc7target.PART} {args.seed}"), [], []
    slices = sorted((site, kind) for tile in grid.values() for site, kind in tile["sites"].items() if kind in ("SLICEL", "SLICEM") and not missing(site))
    for site, kind in slices:
        for letter in "ABCD":
            place.append((f"t{len(place)}", f"{site}/{letter}6LUT"))
            cells.append(("LUT6", {"INIT": chance.getrandbits(64)}))
    lower = sorted(site for tile in grid.values() for site, kind in tile["sites"].items() if kind in ("FIFO18E1", "RAMB18E1") and int(site.rsplit("Y", 1)[1]) % 2 == 0)
    for site in lower:
        x, y = map(int, re.search(r"X(\d+)Y(\d+)", site).groups())
        place.append((f"m{len(place)}", f"RAMB36_X{x}Y{y // 2}/RAMB36E1"))
        cells.append(("RAMB36E1", {f"INIT_{n:02X}": chance.getrandbits(256) for n in range(0x80)} | {f"INITP_{n:02X}": chance.getrandbits(256) for n in range(0x10)}))
    args.run.mkdir()
    for inverse in (False, True):
        folder = args.run / f"contents-{args.seed}{'-inverse' if inverse else ''}"
        folder.mkdir()
        contents = {}
        with (folder / "probe.v").open("w") as out:
            out.write("module content_fill();\n")
            for (name, _), (kind, values) in zip(place, cells):
                bits = 64 if kind == "LUT6" else 256
                text = {key: f"{bits}'h{value ^ (2 ** bits - 1) * inverse:0{bits // 4}x}" for key, value in values.items()}
                contents[name] = {"primitive": kind} | text
                settings = ", ".join(f".{key}({value})" for key, value in text.items())
                if kind == "LUT6":
                    out.write(f"{LOCK} LUT6 #({settings}) {name} ({', '.join(f'.I{i}(1)' for i in range(6))}, .O());\n".replace("(1)", "(1'b1)"))
                else:
                    out.write(f'(* DONT_TOUCH = "TRUE" *) RAMB36E1 #({settings}) {name} ();\n')
            out.write("endmodule\n")
        (folder / "contents.json").write_text(json.dumps(contents) + "\n")
        (folder / "place.tsv").write_text("".join(f"{name}\t{where}\n" for name, where in place))
    (args.run / "predictions.json").write_text(json_text({"part": xc7target.PART, "database_revision": args.revision, "script_sha256": digest(Path(__file__)), "cells": len(place),
                                                         "files_sha256": {str(path.relative_to(args.run)): digest(path) for path in sorted(args.run.glob("*/*"))}}))
    print(len(slices) * 4, "look-up tables,", len(lower), "block RAMs")


if __name__ == "__main__":
    main()
