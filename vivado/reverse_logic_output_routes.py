#!/usr/bin/env python3
"""Prepare controls for requested output switches that Vivado used in the baseline."""

import argparse
from pathlib import Path
import re

from logic_output_routes import table, WIRE_START
from slicem_wide_ram import write_files
import xc7target


def alternatives(root, tile_type):
    fields = root / f"segbits_{tile_type.lower()}.db"
    return [tuple(line.split()[0].split(".")[1:]) for line in fields.read_text().splitlines()]


def prepare(baseline, output, database):
    choices = table(baseline / "choices.tsv")
    observed = table(baseline / "switch-observations.tsv")
    switches = {side: alternatives(database, side) for side in ("INT_L", "INT_R")}
    targets = [(baseline / "targets.tsv").read_text().splitlines()[0]]
    intended = [(baseline / "intended.tsv").read_text().splitlines()[0]]
    for index, (record, choice) in enumerate(zip(observed, choices, strict=True)):
        if record["feature"] != choice["feature"]:
            raise ValueError("Switch observations disagree with the planned placements")
        if record["mode"] != "already-routed":
            continue
        tile_type, destination, source = record["feature"].split(".")
        tile = f"{tile_type}_{choice['tile'].rsplit('_', 1)[-1]}"
        route = [re.sub(r"^<[0-9]+>", "", wire) for wire in record["route"].split()]
        mux = f"{tile}/{destination}"
        if mux not in route:
            raise ValueError(f"Missing {mux} from the route for {choice['source']}")
        geometry = re.fullmatch(r"([NESW][NESWLR])(\d+)BEG(.*)", destination)
        if geometry:
            direction, length, endpoint = geometry.groups()
            preferred = f"{direction}{'2' if length != '2' else '4'}BEG{endpoint}"
        else:
            direction, preferred = "", None
        candidates = sorted({target for target, wire in switches[tile_type]
                             if wire == source and target != destination and WIRE_START.fullmatch(target)},
                            key=lambda target: (target != preferred, not target.startswith(direction), target))
        if not candidates:
            raise ValueError(f"No alternate output switch for {record['feature']}")
        net = f"drivers_{index}"
        original = f"{tile}/{tile_type}.{source}->>{destination}"
        changed = f"{tile}/{tile_type}.{source}->>{candidates[0]}"
        row = str(int(tile.rsplit("Y", 1)[1]) // 50)
        targets.append("\t".join((net, mux, route[0], route[-1], choice["source"], choice["sink"],
                                  tile_type[-1], row, original)))
        intended.append(f"{net}\t{changed}")
    if len(targets) == 1:
        raise ValueError("None of the requested switches were used in the baseline")

    write_files(output, {"targets.tsv": "\n".join(targets) + "\n", "intended.tsv": "\n".join(intended) + "\n"})
    for name in ("baseline-driver.tcl", "baseline.bit", "baseline.dcp", "imux_bank.v", "placements.tsv"):
        (output / name).symlink_to((baseline / name).resolve(strict=True))
    print(f"Prepared {len(targets)-1} switches to verify by redirecting their original routes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    prepare(args.baseline, args.output, xc7target.database(args.openxc7))


if __name__ == "__main__":
    main()
