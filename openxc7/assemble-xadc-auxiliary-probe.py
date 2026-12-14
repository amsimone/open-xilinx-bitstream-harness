#!/usr/bin/env python3
"""Assemble the measured I/O fields of the routed Basys 3 XADC auxiliary fixture."""

import argparse
from collections import defaultdict
import json
from pathlib import Path

from prjxray_corrections import PART, digest, populate_overlay
from xadc_assembly import merge_entries, prepare as prepare_monitor


DEFINITION = "basys3-xadc-auxiliary-pads.json"
PAIR_TRANSFER = "basys3-xadc-auxiliary-channel15-pair.json"
SINGLE_TRANSFER = "basys3-xadc-auxiliary-channel15-single-pads.json"


def route_features(channel, pad):
    result = set()
    for row in channel["analog_routes"]:
        if row["port"] != f"aux_{pad}":
            continue
        for pip in row["pips"].split():
            tile, switch = pip.split("/", 1)
            source, destination = switch.split(".", 1)[1].split("->")
            result.add(f"{tile}.{destination}.{source}")
    if len(result) != 3:
        raise ValueError(f"Incomplete dedicated analog route for pad {pad}")
    return result


def prepare(fasm, database, definitions, channel, selected, output):
    definition = definitions / DEFINITION
    record = json.loads(definition.read_text())
    if record["part"] != PART or record["status"] != "controlled-xadc-auxiliary-pads-transferred":
        raise ValueError("Expected measured Basys 3 XADC analog pad settings")
    hashes = {definition.name: digest(definition)}
    if channel == 15:
        pair_path = definitions / PAIR_TRANSFER
        trace = json.loads(pair_path.read_text())
        if (trace["part"] != PART or trace["channel"] != channel
                or trace["status"] != "controlled-xadc-auxiliary-pad-pair-transferred"
                or trace["source_definition_sha256"] != hashes[definition.name]):
            raise ValueError("Expected the measured Basys 3 channel-15 pair or its detached control")
        hashes[pair_path.name] = digest(pair_path)
        if selected in ("p", "n"):
            single_path = definitions / SINGLE_TRANSFER
            single = json.loads(single_path.read_text())
            if (single["part"] != PART or single["channel"] != channel or single["tile"] != trace["tile"]
                    or single["status"] != "controlled-xadc-auxiliary-single-pads-transferred"
                    or single["source_definition_sha256"] != hashes[definition.name]
                    or single["paired_detached_sha256"] != trace["detached_sha256"]):
                raise ValueError("Expected the measured Basys 3 channel-15 single-pad removals")
            hashes[single_path.name] = digest(single_path)
    else:
        trace = record["channels"][str(channel)]
    tile = trace["tile"]
    lines = fasm.read_text().splitlines()
    expected = {pad: route_features(trace, pad) for pad in ("p", "n")}
    full_routes = expected["p"] | expected["n"]
    if not full_routes <= set(lines):
        raise ValueError(f"FASM does not include both recorded channel {channel} analog pad routes")

    tables = defaultdict(dict)
    updated = [line for line in lines if not line.startswith((f"{tile}.IOB_Y0.", f"{tile}.IOB_Y1."))
               and line not in full_routes]
    for pad in selected:
        feature = f"XADC_ANALOG_PAD_{pad.upper()}"
        removed = record["tile_relative_pad_fields"][pad]
        if len(removed) != 6 or any(removed.values()):
            raise ValueError(f"Unexpected frame changes for the auxiliary pad {pad}")
        tables["segbits_riob33.db"][f"RIOB33.{feature}"] = " ".join(sorted(removed))
        updated.append(f"{tile}.{feature}")
        for name in sorted(expected[pad]):
            location, route = name.split(".", 1)
            kind = location.rsplit("_X", 1)[0]
            tables[f"ppips_{kind.lower()}.db"][f"{kind}.{route}"] = "always"
            updated.append(name)

    output.mkdir()
    monitor = prepare_monitor(output, fasm, database, definitions)
    overlay = output / "artix7"
    overlay.mkdir()
    updated_tables = {name: merge_entries(monitor / name, values) for name, values in tables.items()}
    populate_overlay(monitor, overlay, updated_tables, {"definitions", "overlay.json"})
    for name, contents in updated_tables.items():
        if not (overlay / name).exists():
            (overlay / name).write_text(contents)
    result = output / "auxiliary.fasm"
    result.write_text("\n".join(updated) + "\n")
    evidence = {"part": PART, "channel": channel, "selected_pads": selected or "none",
                "definitions_sha256": hashes, "fasm_sha256": digest(fasm),
                "output_fasm_sha256": digest(result), "tables_sha256": {name: digest(overlay / name) for name in tables}}
    (output / "auxiliary-profile.json").write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("fasm", "database", "definitions"):
        parser.add_argument(name, type=Path)
    parser.add_argument("channel", type=int, choices=(6, 7, 15))
    parser.add_argument("pads", choices=("none", "p", "n", "pn"))
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    prepare(args.fasm.resolve(strict=True), args.database.resolve(strict=True), args.definitions,
            args.channel, "" if args.pads == "none" else args.pads, args.output.resolve())


if __name__ == "__main__":
    main()
