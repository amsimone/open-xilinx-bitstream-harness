#!/usr/bin/env python3
"""Verify SLICEM storage controls and INIT data with placed Vivado banks."""

import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
from random import Random

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import position, route_counts
from lut_bank import BELS, PART, digest, physical_sites
from verify_lut_bank import relative_coordinate, site_slot
from verify_lut_sweep import decode_bits
from verify_ram_reference import compact_masks
import xc7target


MODES = {
    "logic": ("LUT6", 64, (0, 0, 0)),
    "ram64": ("RAMS64E", 64, (1, 0, 0)),
    "ram32": ("RAMS32", 32, (1, 0, 1)),
    "srl32": ("SRLC32E", 32, (0, 1, 0)),
    "srl16": ("SRL16E", 16, (0, 1, 1)),
}
FEATURES = ("RAM", "SRL", "SMALL")
ADDR_PINS = {
    "RAMS64E": [(f"ADR{i}", (f"A{i + 1}", f"WA{i + 1}")) for i in range(6)],
    "RAMS32": [(f"ADR{i}", (f"A{i + 1}", f"WA{i + 1}")) for i in range(5)],
    "SRLC32E": [(f"A[{i}]", (f"A{i + 2}",)) for i in range(5)],
    "SRL16E": [(f"A{i}", (f"A{i + 2}",)) for i in range(4)],
}
PILOT_INIT = {"logic": 0xABCDEF0123456789, "ram64": 0xABCDEF0123456789, "ram32": 0x97316B42,
              "srl32": 0x97316B42, "srl16": 0x5B42}


def locations(metadata, database, mode, batch, size):
    grid = database.grid()
    available = [(site, tile, kind, row) for site, tile, kind, row in physical_sites(database, metadata)
                 if grid.gridinfo_at_tilename(tile).sites[site] == "SLICEM"]
    if mode:
        rows = available[(batch - 1) * size:batch * size]
        chosen = [(site, tile, mode) for site, tile, _, _ in rows]
    else:
        groups = ([row for row in available if row[2] == kind and row[3] == 1][:len(MODES)]
                  for kind in ("CLBLM_L", "CLBLM_R"))
        chosen = [(site, tile, variant) for group in groups
                  for (site, tile, _, _), variant in zip(group, MODES, strict=True)]
    if not chosen:
        raise ValueError("The SLICEM bank has no requested sites")
    return {f"u_{index * 4 + slot:03d}": (site, tile, variant, bel)
            for index, (site, tile, variant) in enumerate(chosen) for slot, bel in enumerate(BELS)}


def write_source(cells, pilot):
    top = "slicem_mode_pilot" if pilot else "slicem_storage_bank"
    lines = [f"module {top}(input wire clk, input wire switch0, input wire switch1, output wire led);",
             "    reg [5:0] address = 6'b100111;",
             "    always @(posedge clk) address <= {address[4:0], address[5] ^ address[4] ^ switch0};"]
    if pilot:
        lines.extend((f"    wire [{len(cells) - 1}:0] outputs;", "    assign led = ^outputs;"))
    for index, (name, (site, _, mode, bel)) in enumerate(cells.items()):
        lines.append(f'    (* DONT_TOUCH = "TRUE", LOC = "{site}", BEL = "{bel}" *)')
        width = MODES[mode][1]
        initial = PILOT_INIT[mode] if pilot else 0
        literal = f"{width}'h{initial:0{width // 4}X}"
        output = f"outputs[{index}]" if pilot else ("led" if index == 0 else "")
        if mode == "logic":
            address = ", ".join(f".I{i}(address[{i}])" for i in range(6))
            instance = f"LUT6 #(.INIT({literal})) {name} ({address}, .O({output}));"
        elif mode.startswith("ram"):
            address = ", ".join(f".A{i}(address[{i}])" for i in range(width.bit_length() - 1))
            instance = (f"RAM{width}X1S #(.INIT({literal})) {name} ({address}, .D(address[{index % 4}]), "
                        f".WCLK(clk), .WE(switch1), .O({output}));")
        else:
            shift = f".D(address[{index % 4}]), .CLK(clk), .CE(switch1), .Q({output})"
            if mode == "srl32":
                instance = f"SRLC32E #(.INIT({literal})) {name} (.A(address[4:0]), {shift}, .Q31());"
            else:
                address = ", ".join(f".A{i}(address[{i}])" for i in range(4))
                instance = f"SRL16E #(.INIT({literal})) {name} ({address}, {shift});"
        lines.append("    " + instance)
    return "\n".join([*lines, "endmodule", ""])


def settings(cells, transfer, batch):
    storage = {name: MODES[mode][1] for name, (_, _, mode, _) in cells.items() if mode != "logic"}
    cases = {"zero": dict.fromkeys(storage, 0)}
    if transfer:
        cases["ones"] = {cell: (1 << width) - 1 for cell, width in storage.items()}
    else:
        for plane in range(7):
            cases[f"plane{plane}"] = {cell: sum(1 << index for index in range(width) if (index + 1) >> plane & 1)
                                     for cell, width in storage.items()}
    random = Random(62553 + batch)
    if transfer and {mode for _, _, mode, _ in cells.values()} == {"ram32"}:
        palette = random.sample(range(1 << 32), (len(storage) + 999) // 1000)
        cases["held_out"] = {cell: palette[int(cell[2:]) // 1000] for cell in storage}
    elif transfer:
        palette = [random.getrandbits(32) for _ in range(16)]
        cases["held_out"] = {cell: random.choice(palette) for cell in storage}
    else:
        cases["held_out"] = {cell: random.getrandbits(width) for cell, width in storage.items()}
    text = "case\tcell\tinit\n" + "".join(
        f"{case}\t{cell}\t{storage[cell]}'h{value:0{storage[cell] // 4}X}\n"
        for case, values in cases.items() for cell, value in values.items()
    )
    return cases, text


def mode_positions(database, cells):
    grid = database.grid()
    by_place = {}
    for site, tile, variant, bel in cells.values():
        info = grid.gridinfo_at_tilename(tile)
        mapper = grid.get_tile_segbits_at_tilename(tile)
        prefix = f"{info.tile_type}.SLICEM_X0.{bel[0]}LUT."
        for feature, value in zip(FEATURES, MODES[variant][2]):
            (_, bit), = mapper.feature_to_bits(info.bits, prefix + feature)
            coord = f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32
            if coord in by_place or not bit.isset:
                raise ValueError(f"Unexpected X-Ray memory mode role at {site}/{bel}")
            by_place[coord] = value
    return by_place


def check_ram32_roster(run, cells, cases):
    if sorted((run / "ram32-cells.txt").read_text().splitlines()) != sorted(cells):
        raise ValueError("Vivado's RAMS32 roster differs from the planned bank")
    # Identical words on all four LUTs let the complete frame comparison
    # test every physical BEL without tracking Vivado's macro permutation.
    for case in cases.values():
        words = defaultdict(set)
        for name, value in case.items():
            words[cells[name][0]].add(value)
        if any(len(values) != 1 for values in words.values()):
            raise ValueError("The RAM32 matrix contains different words within a slice")
    return cells


def check_placement(run, cells):
    with (run / "actual.tsv").open() as source:
        rows = list(csv.DictReader(source, delimiter="\t"))
    actual = {row["cell"]: row for row in rows}
    if actual.keys() != cells.keys() or len(rows) != len(cells):
        raise ValueError("Vivado placed a different set of storage cells")
    by_place = {}
    for name, (site, tile, variant, _) in cells.items():
        row = actual[name]
        bel = row["bel"].removeprefix("SLICEM.")
        if row["site"] != site or bel not in BELS or row["ref"] != MODES[variant][0]:
            raise ValueError(f"Unexpected placed resource for {name}: {row}")
        by_place[name] = site, tile, variant, bel
    if {(site, bel) for site, _, _, bel in by_place.values()} != {(site, bel) for site, _, _, bel in cells.values()}:
        raise ValueError("An expected SLICEM LUT BEL is missing")
    refs = Counter(row["ref"] for row in rows)
    expected = {(name, logical, pin): refs[name] for name in ADDR_PINS if refs[name]
                for logical, pins in ADDR_PINS[name] for pin in pins}
    with (run / "address-pins.tsv").open() as source:
        measured = {(row["ref"], row["logical_pin"], row["physical_pin"]): int(row["count"])
                    for row in csv.DictReader(source, delimiter="\t")}
    if measured != expected:
        raise ValueError("The physical addresses of the storage bank cells differ from the calibrated mapping")
    return by_place


def lut_positions(database, lut_model, cells):
    grid = database.grid()
    positions = {}
    claimed = set()
    for name, (site, tile, mode, bel) in cells.items():
        if mode == "logic":
            continue
        info = grid.gridinfo_at_tilename(tile)
        geometry = info.bits[BlockType.CLB_IO_CLK]
        storage = lut_model["templates"][info.tile_type][str(site_slot(site, bel))]
        coordinates = []
        for packed in storage:
            minor, offset, bit, when_set = relative_coordinate(packed)
            coord = f"{geometry.base_address + minor:08x}", geometry.offset + offset, bit
            if coord in claimed or not (0 <= offset < geometry.words and when_set == 1):
                raise ValueError(f"Invalid LUT INIT position at {site}/{bel}")
            coordinates.append(coord)
            claimed.add(coord)
        positions[name] = coordinates
    return positions


def extract(cells, locations, data):
    baseline = data["zero"]
    by_position = {coord: (cell, index) for cell, positions in locations.items()
                   for index, coord in enumerate(positions)}
    codes = defaultdict(int)
    for plane in range(7):
        for coord in baseline ^ data[f"plane{plane}"]:
            if coord not in by_position:
                raise ValueError(f"A storage INIT change extended past its LUT at {position(coord)}")
            codes[coord] |= 1 << plane
    per_cell = {cell: defaultdict(list) for cell in locations}
    for coord, code in codes.items():
        cell, index = by_position[coord]
        per_cell[cell][code - 1].append([index, int(coord not in baseline)])
    templates = {}
    for cell, rows in per_cell.items():
        mode = cells[cell][2]
        if rows.keys() != set(range(MODES[mode][1])):
            raise ValueError(f"Incomplete coded INIT field for {cell} in {mode}")
        ordered = [sorted(rows[index]) for index in range(MODES[mode][1])]
        if templates.setdefault(mode, ordered) != ordered:
            raise ValueError(f"The physical INIT map for {mode} differs between placements")
    return templates


def predicted_changes(cells, settings, templates):
    return {cell: [value for bit, entries in enumerate(templates[cells[cell][2]]) if mask & (1 << bit) for value in entries]
            for cell, mask in settings.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "verify"))
    parser.add_argument("inventory", type=Path)
    parser.add_argument("lut_model", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--mode", choices=("ram32", "srl32"))
    parser.add_argument("--batch", type=int, default=1)
    parser.add_argument("--batch-size", type=int, default=800)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if bool(args.mode) != bool(args.model) or args.batch < 1 or args.batch_size < 1:
        parser.error("Transfer requires a model and mode and positive batch parameters")
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    db = Database(str(root), PART)
    lut_model = json.loads(args.lut_model.read_text())
    if lut_model["part"] != PART or lut_model["status"] != "lut-init-bank-extracted":
        raise ValueError("Expected the verified LUT INIT geometry before testing SLICEM modes")
    cells = locations(args.inventory, db, args.mode, args.batch, args.batch_size)
    cases, matrix = settings(cells, bool(args.model), args.batch)
    mode_bits = mode_positions(db, cells)
    run = args.run
    driver = "slicem_ram_transfer.tcl" if args.mode == "ram32" else "slicem_storage_sweep.tcl"
    reference = {"part": PART, "vivado": "2026.2", "vivado_build": "6713330", "mode": args.mode, "batch": args.batch,
                 "inventory_sha256": digest(args.inventory), "lut_model_sha256": digest(args.lut_model),
                 "part_yaml_sha256": digest(part), "driver_sha256": digest(Path(__file__).with_name(driver))}
    files = {"bank.v": write_source(cells, not args.model), "cases.tsv": matrix,
             "mode-predictions.json": json.dumps({position(c): v for c, v in mode_bits.items()}, indent=2, sort_keys=True) + "\n"}
    if args.model:
        model = json.loads(args.model.read_text())
        if model["part"] != PART or model["status"] != "controlled-slicem-storage-extracted":
            raise ValueError("Expected the measured SLICEM storage calibration")
        templates = model["templates"]
        reference["model_sha256"] = digest(args.model)
        files["init-predictions.json"] = json.dumps({case: predicted_changes(cells, values, templates)
                                                       for case, values in cases.items()}, indent=2, sort_keys=True) + "\n"
    files["experiment.json"] = json.dumps(reference, indent=2, sort_keys=True) + "\n"
    if args.phase == "prepare":
        run.mkdir()
        for name, contents in files.items():
            (run / name).write_text(contents)
        print(f"Prepared {len(cells)} LUTs in {len(cells) // 4} SLICEM slices")
        return
    if any((run / name).read_text() != contents for name, contents in files.items()) or (run / "settings.tsv").read_text() != matrix:
        raise ValueError("The SLICEM fixture, saved predictions, or applied INIT cases changed")
    ram32 = args.mode == "ram32"
    placed = check_ram32_roster(run, cells, cases) if ram32 else check_placement(run, cells)
    physical = lut_positions(db, lut_model, placed)
    bitread = args.openxc7 / "bin/bitread"
    streams = {case: run / f"{case}.bit" for case in cases}
    origin = run / "reference.bit"
    data = {case: decode_bits(bitread, part, stream) for case, stream in streams.items()}
    data["reference"] = decode_bits(bitread, part, origin)
    cases["reference"] = {name: PILOT_INIT[mode] if not args.model else 0
                          for name, (_, _, mode, _) in placed.items() if mode != "logic"}
    baseline = data["zero"]
    if ram32 and any(coord in baseline for positions in physical.values() for coord in positions):
        raise ValueError("RAM32 zero INIT leaves unexpected data at a planned LUT")
    if not args.model:
        templates = extract(placed, physical, data)
        reference["templates"] = templates
    for name, observed in data.items():
        if any((coord in observed) != bool(value) for coord, value in mode_bits.items()):
            raise ValueError(f"SLICEM RAM/SRL/SMALL controls differ from the recorded mode in {name}")
        expected = {physical[cell][index]: value
                    for cell, local in predicted_changes(placed, cases[name], templates).items() for index, value in local}
        if (baseline ^ observed) != expected.keys() or any((coord in baseline) == bool(value) for coord, value in expected.items()):
            raise ValueError(f"The complete decoded SLICEM frame data differs in {name}")
    placement_files = ("ram32-cells.txt",) if ram32 else ("actual.tsv", "address-pins.tsv")
    reference.update(
        status="controlled-slicem-storage-transferred" if args.model else "controlled-slicem-storage-extracted",
        scope="RAM, SRL and SMALL mode controls and storage INIT maps at fixed SLICEM sites",
        sites=sorted({site for site, _, _, _ in cells.values()}), positions=len(mode_bits),
        controlled_frame_masks=compact_masks(set(mode_bits)), exact_init_frame_matches=list(data),
        route_counts=route_counts(run / "route-status.rpt"), checkpoint_sha256=digest(run / "reference.dcp"),
        evidence_sha256={name: digest(run / name) for name in (*files, *placement_files, "settings.tsv")},
        bitstreams_sha256={name: digest(path) for name, path in (*streams.items(), ("reference", origin))},
    )
    if ram32:
        reference["placement_evidence"] = "RAMS32 cell roster and absolute mode and INIT values at the planned BELs"
    (run / "slicem-storage-verification.json").write_text(json.dumps(reference, indent=2, sort_keys=True) + "\n")
    print(f"Verified {len(mode_bits)} SLICEM mode positions and {len(data)} complete INIT frame images")


if __name__ == "__main__":
    main()
