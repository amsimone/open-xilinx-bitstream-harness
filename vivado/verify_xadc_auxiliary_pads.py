#!/usr/bin/env python3
"""Check the full frame changes for native XADC auxiliary pad controls."""

import argparse
import csv
from functools import partial
import json
from pathlib import Path
import re

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import coordinate, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, relative_fields, to_absolute, to_relative
from verify_ram_reference import compact_masks


def read_table(path):
    with path.open() as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def check_region(run, read, grid, pins):
    rows = read_table(run / "pn/auxiliary-routes.tsv")
    if len(rows) != 2 or {row["port"] for row in rows} != {"aux_p", "aux_n"}:
        raise ValueError(f"Expected both XADC auxiliary pad routes in {run}")
    sites = {pins[row["pin"]]["tile"] for row in rows}
    if len(sites) != 1:
        raise ValueError(f"Expected the positive and negative pads of one I/O tile in {run}")
    tile, = sites
    channel_ids = set()
    for row in rows:
        side = row["port"][-1].upper()
        channel = re.fullmatch(rf"monitor/VAUX{side}\[(\d+)\]", row["monitor_pin"])
        if channel is None or pins[row["pin"]]["site"] != row["buffer_site"]:
            raise ValueError(f"Unexpected auxiliary package connection in {run}")
        index = channel[1]
        channel_ids.add(index)
        pad = 0 if side == "P" else 1
        expected = (f"{tile}/RIOB33.IOB_PADOUT{pad}->RIOB_MONITOR_{side}",
                    f"MONITOR_VERT_VAUX{side}{index}->MONITOR_VAUX{side}{index}")
        if (row["standard"] != "LVCMOS18" or len(row["pips"].split()) != 3
                or any(term not in row["pips"] for term in expected)):
            raise ValueError(f"The dedicated analog route differs for {row['pin']}")
    if len(channel_ids) != 1:
        raise ValueError(f"The XADC pads do not use the same auxiliary channel in {run}")
    return channel_ids.pop(), rows, native_changes(run, read, grid, tile)


def native_changes(run, read, grid, tile):
    info = grid.gridinfo_at_tilename(tile)
    if info.tile_type != "RIOB33":
        raise ValueError(f"Unexpected XADC auxiliary tile type in {tile}")
    window = info.bits[BlockType.CLB_IO_CLK]
    reference = read(run / "reference.bit")
    signed, records = {}, {}
    for side in ("p", "n", "pn"):
        variant = run / side
        observed = changes(reference, read(variant / "detached.bit"))
        relative = relative_fields(observed, window)
        if (len(relative) != len(observed) or len(relative) != (12 if side == "pn" else 6)
                or any(relative.values())):
            raise ValueError(f"Unexpected complete signed delta when removing {side} from {tile}")
        signed[side] = relative
        records[side] = {"signed_delta": to_absolute(observed), "routes": route_counts(variant / "route-status.rpt"),
                         "bitstream_sha256": digest(variant / "detached.bit")}
    if signed["p"].keys() & signed["n"].keys() or (signed["p"] | signed["n"]) != signed["pn"]:
        raise ValueError(f"The controlled XADC pad changes do not compose in {tile}")
    digital = run / "digital/reference.bit"
    comparison = to_relative(relative_fields(changes(read(digital), reference), window))
    record = {"tile": tile, "reference_sha256": digest(run / "reference.bit"), "native_cases": records,
              "digital_reference_sha256": digest(digital), "digital_to_analog_tile_delta": comparison}
    return signed, comparison, record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("channel6", "channel7", "digital_plan"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    db = args.openxc7 / "share/prjxray-db/artix7"
    grid = Database(str(db), PART).grid()
    with (db / PART / "package_pins.csv").open() as stream:
        pins = {row["pin"]: row for row in csv.DictReader(stream)}
    read = partial(read_stream, args.openxc7, db / PART / "part.yaml")
    results = {}
    for expected, run in (("6", args.channel6), ("7", args.channel7)):
        channel, routes, observed = check_region(run, read, grid, pins)
        if expected != channel:
            raise ValueError(f"The reference at {run} does not use channel {expected}")
        results[channel] = observed
        observed[2]["analog_routes"] = routes
    (lower, lower_digital, _), (upper, upper_digital, _) = results.values()
    plan = json.loads(args.digital_plan.read_text())
    if lower != upper or lower_digital != plan["predicted_tile_delta"]:
        raise ValueError("The held-out auxiliary pad changes or the digital calibration inputs differ")
    positive = {key for key, value in upper_digital.items() if value}
    if (positive != set(plan["analog_only_set_positions"]) or plan["part"] != PART
            or {key for key, value in lower_digital.items() if value} != positive):
        raise ValueError("The analog auxiliary bits differ from the digital control prediction")
    physical = []
    for _, _, record in results.values():
        physical.extend(coordinate(key) for key in record["native_cases"]["pn"]["signed_delta"])
    result = {**TOOL, "status": "controlled-xadc-auxiliary-pads-transferred",
              "scope": "Dedicated analog auxiliary pads on Basys 3 package channels 6 and 7 with fixed XADC INIT and placement",
              "controlled_frame_masks": compact_masks(physical), "digital_plan_sha256": digest(args.digital_plan),
              "analog_selectors": sorted(positive), "tile_relative_pad_fields": {p: to_relative(bits) for p, bits in upper.items()},
              "channels": {key: payload[2] for key, payload in results.items()}}
    print(json_text(result), end="")


if __name__ == "__main__":
    main()
