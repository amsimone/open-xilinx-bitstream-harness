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
import xc7target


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


def verify_pair_transfer(run, known, read, grid, prediction_path):
    source = json.loads(known.read_text())
    plan = json.loads(prediction_path.read_text())
    tile = "RIOB33_X43Y79"
    if source["part"] != PART or plan["channel"] != 15:
        raise ValueError("Expected the Basys 3 channel-15 auxiliary pair prediction")
    reference, detached = run / "reference.bit", run / "detached/detached.bit"
    observed = changes(read(reference), read(detached))
    window = grid.gridinfo_at_tilename(tile).bits[BlockType.CLB_IO_CLK]
    relative = to_relative(relative_fields(observed, window))
    if (to_absolute(observed) != plan["signed_delta"] or len(observed) != 12
            or relative != source["tile_relative_pad_fields"]["pn"]):
        raise ValueError("The complete signed channel-15 changes do not match the earlier paired pad profile")
    analog = read_table(run / "detached/auxiliary-routes.tsv")
    if {row["monitor_pin"] for row in analog} != {"monitor/VAUXP[15]", "monitor/VAUXN[15]"}:
        raise ValueError("Unexpected XADC monitor routes for the channel-15 holdout")
    for row in analog:
        positive = row["monitor_pin"].endswith("P[15]")
        side, pin, pad = ("P", "N2", 0) if positive else ("N", "N1", 1)
        expected = f"{tile}/RIOB33.IOB_PADOUT{pad}->RIOB_MONITOR_{side}"
        if row["pin"] != pin or row["standard"] != "LVCMOS18" or expected not in row["pips"].split():
            raise ValueError(f"Unexpected physical analog source for channel 15 pad {side}")
    return {**TOOL, "status": "controlled-xadc-auxiliary-pad-pair-transferred", "channel": 15, "tile": tile,
            "scope": "Removal of the paired auxiliary pad buffers on channel 15 with fixed XADC INIT and unrelated routing",
            "source_definition_sha256": digest(known), "predictions_sha256": digest(prediction_path),
            "controlled_frame_masks": compact_masks(observed), "complete_signed_delta": to_absolute(observed),
            "reference_sha256": digest(reference), "detached_sha256": digest(detached), "analog_routes": analog,
            "route_counts": route_counts(run / "detached/route-status.rpt")}


def verify_per_pad_transfer(run, known, read, grid, holdout):
    """Compare single-pad removals on channel 15 with the accepted per-pad fields."""
    source = json.loads(known.read_text())
    tile = "RIOB33_X43Y79"
    if source["part"] != PART or source["status"] != "controlled-xadc-auxiliary-pads-transferred":
        raise ValueError("Expected the accepted Basys 3 auxiliary pad definitions")
    window = grid.gridinfo_at_tilename(tile).bits[BlockType.CLB_IO_CLK]
    reference = holdout / "reference.bit"
    baseline = read(reference)
    cases, signed = {}, {}
    for side, pin, pad in (("p", "N2", 0), ("n", "N1", 1)):
        variant = run / side
        log = (variant / "vivado.log").read_text()
        if f"{holdout.resolve() / 'reference.dcp'} 15 {side}" not in log:
            raise ValueError(f"The {side} removal did not start from the channel-15 holdout checkpoint")
        observed = changes(baseline, read(variant / "detached.bit"))
        relative = relative_fields(observed, window)
        if (len(relative) != len(observed) or len(observed) != 6
                or to_relative(relative) != source["tile_relative_pad_fields"][side]):
            raise ValueError(f"The complete signed change for channel 15 pad {side} differs from the accepted field")
        analog = {row["port"]: row for row in read_table(variant / "auxiliary-routes.tsv")}
        row = analog[f"aux_{side}"]
        expected = f"{tile}/RIOB33.IOB_PADOUT{pad}->RIOB_MONITOR_{side.upper()}"
        if (row["pin"] != pin or row["standard"] != "LVCMOS18"
                or row["monitor_pin"] != f"monitor/VAUX{side.upper()}[15]" or expected not in row["pips"].split()):
            raise ValueError(f"Unexpected physical analog source for channel 15 pad {side}")
        signed[side] = observed
        cases[side] = {"pin": pin, "buffer_site": row["buffer_site"], "pips": row["pips"],
                       "complete_signed_delta": to_absolute(observed),
                       "detached_sha256": digest(variant / "detached.bit"),
                       "route_counts": route_counts(variant / "route-status.rpt")}
    if signed["p"].keys() & signed["n"].keys():
        raise ValueError("The channel 15 single-pad changes overlap")
    paired = changes(baseline, read(holdout / "detached/detached.bit"))
    if signed["p"] | signed["n"] != paired:
        raise ValueError("The channel 15 single-pad changes do not compose to the paired removal")
    return {**TOOL, "status": "controlled-xadc-auxiliary-single-pads-transferred", "channel": 15, "tile": tile,
            "scope": ("Removal of one auxiliary pad buffer at a time on channel 15 with fixed XADC INIT, "
                      "the other pad routed, and unrelated placement and routing unchanged"),
            "prediction": ("tile_relative_pad_fields p and n of the source definition, translated to the "
                           "RIOB33_X43Y79 CLB_IO_CLK window"),
            "source_definition_sha256": digest(known), "reference_sha256": digest(reference),
            "paired_detached_sha256": digest(holdout / "detached/detached.bit"),
            "controlled_frame_masks": compact_masks(paired), "pads": cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("pilot", "heldout", "predictions"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--pair-transfer", action="store_true",
                        help="use the accepted pad definitions, channel-15 work directory and sealed pair prediction")
    parser.add_argument("--per-pad-transfer", action="store_true",
                        help="use the accepted pad definitions, the channel-15 single-pad work directory, "
                             "and the channel-15 holdout directory in place of the prediction")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    db = xc7target.database(args.openxc7)
    grid = Database(str(db), PART).grid()
    with (db / PART / "package_pins.csv").open() as stream:
        pins = {row["pin"]: row for row in csv.DictReader(stream)}
    read = partial(read_stream, args.openxc7, db / PART / "part.yaml")
    if args.per_pad_transfer:
        print(json_text(verify_per_pad_transfer(args.heldout, args.pilot, read, grid, args.predictions)), end="")
        return
    if args.pair_transfer:
        print(json_text(verify_pair_transfer(args.heldout, args.pilot, read, grid, args.predictions)), end="")
        return
    results = {}
    for expected, run in (("6", args.pilot), ("7", args.heldout)):
        channel, routes, observed = check_region(run, read, grid, pins)
        if expected != channel:
            raise ValueError(f"The reference at {run} does not use channel {expected}")
        results[channel] = observed
        observed[2]["analog_routes"] = routes
    (lower, lower_digital, _), (upper, upper_digital, _) = results.values()
    plan = json.loads(args.predictions.read_text())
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
              "controlled_frame_masks": compact_masks(physical), "digital_plan_sha256": digest(args.predictions),
              "analog_selectors": sorted(positive), "tile_relative_pad_fields": {p: to_relative(bits) for p, bits in upper.items()},
              "channels": {key: payload[2] for key, payload in results.items()}}
    print(json_text(result), end="")


if __name__ == "__main__":
    main()
