#!/usr/bin/env python3
"""Reconcile the Basys 3 RAM probe's two bitstreams through the measured INIT map."""

import argparse
from collections import defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path
import re

from prjxray.db import Database

from compare_fasm_replay import route_counts
from ram_init_matrix import INIT_BITS, PROPERTIES
from verify_lut_sweep import decode_bits
import xc7target


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read_open_cell(path):
    modules = json.loads(path.read_text())["modules"]
    matches = [(module, cell) for module in modules.values() for cell in module["cells"].values()
               if cell["type"] == "RAMB36E1_RAMB36E1"]
    if len(matches) != 1:
        raise ValueError("Expected exactly one RAMB36E1 in the open probe")
    return matches[0]


def read_vivado_cell(path):
    text = path.read_text()
    values = {p: int(v, 16) for p, v in re.findall(
        r"^(INITP?_[0-9A-F]{2})\s+hex\s+false\s+256'h([0-9A-Fa-f]+)\s*$", text, re.MULTILINE
    )}
    if set(values) != set(PROPERTIES):
        raise ValueError("Vivado did not report all RAMB36E1 INIT and INITP properties")
    return values


def logical_column_signatures(properties):
    addresses = range(1024)
    values = [
        ((properties[f"INIT_{address // 8:02X}"] >> (address % 8 * 32)) & 0xFFFFFFFF)
        | (((properties[f"INITP_{address // 64:02X}"] >> (address % 64 * 4)) & 0xF) << 32)
        for address in addresses
    ]
    return [sum(((value >> bit) & 1) << index for index, value in enumerate(values)) for bit in range(36)]


def check_pin_permutation(module, cell, permutation):
    for bus, data, parity in (("data", "DIADI", "DIPADIP"), ("read_data", "DOADO", "DOPADOP")):
        wires = {tuple(net["bits"]): int(name[len(bus) + 1:-1])
                 for name, net in module["netnames"].items()
                 if re.fullmatch(rf"{bus}\[[0-9]+\]", name)}
        pin_order = [wires[tuple(cell["connections"][f"{base}{bit}"])]
                     for base, width in ((data, 32), (parity, 4)) for bit in range(width)]
        if pin_order != permutation:
            raise ValueError(f"Physical open RAM pin assignment disagrees with the {bus} INIT ordering")


def compact_masks(positions):
    frames = defaultdict(lambda: defaultdict(int))
    for frame, word, bit in positions:
        frames[int(frame, 16)][word] |= 1 << bit
    patterns = defaultdict(list)
    for frame, words in sorted(frames.items()):
        patterns[tuple(sorted(words.items()))].append(frame)
    result = []
    for masks, addresses in patterns.items():
        ranges = []
        for address in addresses:
            if ranges and address == ranges[-1][0] + ranges[-1][1]:
                ranges[-1][1] += 1
            else:
                ranges.append([address, 1])
        result.append({
            "frame_ranges": [{"first": f"{address:08x}", "frames": length} for address, length in ranges],
            "word_masks": {str(word): f"{mask:08x}" for word, mask in masks},
        })
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("vivado_reference", type=Path)
    parser.add_argument("sweep", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    build, reference, sweep = args.build, args.vivado_reference, args.sweep
    verification_path = sweep / "verification.json"
    verification = json.loads(verification_path.read_text())
    mapping = sweep / "init-coordinate-map.tsv"
    if (verification["checkpoint_sha256"] != digest(reference / "reference.dcp")
            or verification["mapping_sha256"] != digest(mapping)
            or verification["held_out_result"] != "exact-decoded-frame-data-match"):
        raise ValueError("The verified sweep and Vivado reference checkpoint do not match")
    route_counts(reference / "route-status.rpt")
    root = xc7target.database(args.openxc7)
    part = root / verification["part"] / "part.yaml"
    bitread = args.openxc7 / "bin/bitread"
    routed_json = build / "routed.json"
    module, cell = read_open_cell(routed_json)
    if cell["attributes"]["NEXTPNR_BEL"].split("/")[0] != verification["site"]:
        raise ValueError("The build and the Vivado sweep use different sites")
    open_init = {p: int(cell["parameters"].get(p, "0"), 2) for p in PROPERTIES}
    cell_report = reference / "hardblock-properties.rpt"
    vivado_init = read_vivado_cell(cell_report)

    logical = logical_column_signatures(vivado_init)
    if len(set(logical)) != 36:
        raise ValueError("RAM initialization pattern does not distinguish all 36 logical bit lanes")
    permutation = [logical.index(signature) for signature in logical_column_signatures(open_init)]
    if set(permutation) != set(range(36)):
        raise ValueError("Open and Vivado INIT parameters do not have the same logical bits")
    check_pin_permutation(module, cell, permutation)

    grid = Database(str(root), verification["part"]).grid()
    tile, = (name for name in grid.tiles() if verification["site"] in grid.gridinfo_at_tilename(name).sites)
    info = grid.gridinfo_at_tilename(tile)
    mapper = grid.get_tile_segbits_at_tilename(tile)
    predicted = {"open": set(), "vivado": set()}
    controlled = set()
    with mapping.open() as source:
        for row in csv.DictReader(source, delimiter="\t"):
            prop = row["property"]
            bit = int(row["bit"])
            coord = row["frame"], int(row["word"]), int(row["frame_bit"])
            section, word = prop.split("_")
            index = int(word, 16)
            half = bit % 2
            local_prop = f"{section}_{index // 2:02X}"
            local_bit = (index % 2) * 128 + bit // 2
            name = f"{info.tile_type}.RAMB18_Y{half}.{local_prop}"
            (block, reference_bit), = mapper.feature_to_bits(info.bits, name, local_bit)
            candidate = f"{reference_bit.word_column:08x}", reference_bit.word_bit // 32, reference_bit.word_bit % 32
            if block.name != "BLOCK_RAM" or not reference_bit.isset or coord != candidate:
                raise ValueError(f"Vivado and X-Ray assignments differ for {prop}[{bit}]")
            controlled.add(coord)
            for label, values in (("open", open_init), ("vivado", vivado_init)):
                if (values[prop] >> bit) & 1:
                    predicted[label].add(coord)
    if len(controlled) != INIT_BITS:
        raise ValueError("Incomplete measured RAMB36E1 INIT map")

    observed = {}
    streams = {"open": build / "design.bit", "vivado": reference / "reference.bit"}
    for label, stream in streams.items():
        observed[label] = {coord for coord in decode_bits(bitread, part, stream)
                           if int(coord[0], 16) >> 23 == 1}
        if observed[label] != predicted[label]:
            raise ValueError(f"{label} RAM contents disagree with the measured map at "
                             f"{len(observed[label] ^ predicted[label])} positions")
    result = {
        "part": verification["part"], "site": verification["site"], "tile": tile,
        "scope": "All INIT and INITP bits at the routed RAMB36E1 site",
        "status": "controlled-ram-init-verified",
        "experiment": verification, "verification_sha256": digest(verification_path),
        "xray_reference": {
            "matched_positions": len(controlled),
            "tile_type": info.tile_type,
            "rule": "For parameter index n and bit b, use RAMB18_Y(b mod 2), "
                    "parameter index floor(n/2), and bit 128*(n mod 2)+floor(b/2).",
        },
        "controlled_frame_masks": compact_masks(controlled),
        "build_comparison": {
            "result": "Both streams match every INIT and INITP bit predicted from their cell properties",
            "open_physical_to_logical_pin_order": permutation,
            "differing_data_positions_between_builds": len(observed["open"] ^ observed["vivado"]),
            "open_routed_json_sha256": digest(routed_json),
            "vivado_properties_sha256": digest(cell_report),
            "observed_set_positions": {label: len(bits) for label, bits in observed.items()},
            "bitstreams_sha256": {label: digest(stream) for label, stream in streams.items()},
        },
    }
    (sweep / "ram-init-evidence.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(f"Verified {len(controlled)} INIT coordinates and explained "
          f"{result['build_comparison']['differing_data_positions_between_builds']} differences by pin ordering")


if __name__ == "__main__":
    main()
