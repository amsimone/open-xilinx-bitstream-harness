#!/usr/bin/env python3
"""Rank unchecked GFAN continuations from an existing routed LUT input bank."""

import argparse
from collections import defaultdict
import csv
from pathlib import Path


def read_table(path):
    with path.open() as source:
        return list(csv.DictReader(source, delimiter="\t"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bank", type=Path, help="routed GFAN bank directory")
    parser.add_argument("ledger", type=Path, help="interconnect routing template table")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    remaining = defaultdict(list)
    for row in read_table(args.ledger):
        if row["upstream_mapping"] != "named" or int(row["controlled_tiles"]) or int(row["replayed_tiles"]):
            continue
        kind, destination, source = row["feature"].split(".")
        if destination.startswith(("FAN_ALT", "BYP_ALT")) and source in {"GFAN0", "GFAN1"}:
            remaining[kind, source].append(destination)

    intended = ["net\tpip"]
    targets = ["net\tmux\tsource_node\tsink_node\tsource\tsink\torientation\trow\tmux_pip"]
    for row in read_table(args.bank / "clock-routes.tsv"):
        net, tile, selector = (row[field] for field in ("net", "tile", "gfan"))
        kind = tile.rpartition("_X")[0]
        pending = remaining[kind, selector]
        if not pending:
            continue
        destination = pending.pop(0)
        path = row["route"].strip().removeprefix("{").removesuffix("}").split()
        gfan, imux, sink = path[-3:]
        if gfan != f"{tile}/{selector}" or not imux.startswith(f"{tile}/IMUX"):
            raise ValueError(f"The {net} route does not end at the intended GFAN and IMUX")
        old = f"{tile}/{kind}.{selector}->>{imux.split('/')[1]}"
        intended.append(f"{net}\t{tile}/{kind}.{selector}->>{destination}")
        channel = int(row["channel"])
        clock_row = int(tile.rsplit("Y", 1)[1]) // 50
        targets.append("\t".join((net, imux, path[0], sink, f"buffer_{channel:02d}", row["sink"],
                                  kind[-1], str(clock_row), old)))
    if len(intended) == 1:
        parser.error("no unchecked GFAN continuations match the routed bank")

    args.output.mkdir()
    for name in ("baseline.dcp", "baseline.bit", "baseline-driver.tcl", "imux_bank.v", "placements.tsv"):
        (args.output / name).symlink_to((args.bank / name).resolve(strict=True))
    for name, lines in (("targets.tsv", targets), ("intended.tsv", intended)):
        (args.output / name).write_text("\n".join(lines) + "\n")
    print(f"Prepared {len(intended) - 1} GFAN switch continuations")


if __name__ == "__main__":
    main()
