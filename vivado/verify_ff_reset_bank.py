#!/usr/bin/env python3
"""Extract and transfer synchronous reset-value masks for placed FFs."""

import argparse
from collections import defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path
from random import Random

from prjxray.db import Database

from compare_fasm_replay import position, route_counts
from ff_init_bank import BELS, FF_SLOTS
from lut_bank import PART, digest
from verify_ff_init_bank import read_bank
from verify_lut_bank import relative_coordinate, relative_text, windows_by_word
from verify_lut_sweep import decode_bits
from verify_ram_reference import compact_masks
import xc7target


def mutation_plan(names, patterns, seed, transfer):
    if transfer:
        random = Random(seed)
        held_out = {name for name in names if random.getrandbits(1)}
        if not held_out or len(held_out) == len(names):
            raise ValueError("The held-out experiment must mix reset and set FFs")
        return {"all_set": set(names), "held_out": held_out}
    return {
        case: {name for name, cell in names.items() if values[cell["slot"]][0]}
        for case, values in patterns.items() if case.startswith("init_") or case == "held_out"
    }


def mapped_positions(names, tiles, templates):
    cells = {}
    for name, cell in names.items():
        tile = tiles[cell["tile"]]
        geometry = tile["geometry"]
        role = templates[tile["type"]][str(cell["slot"])]
        minor, word, bit, active = relative_coordinate(role)
        if not (0 <= minor < geometry.frames and 0 <= word < geometry.words and 0 <= bit < 32):
            raise ValueError(f"Reset role falls outside {cell['tile']}")
        coord = (f"{geometry.base_address + minor:08x}", geometry.offset + word, bit)
        cells[name] = coord, bool(active)
    if len({coord for coord, _ in cells.values()}) != len(names):
        raise ValueError("The reset roles alias physical positions")
    return cells


def extract(tiles, grid, baseline, differences):
    owners = windows_by_word(tiles)
    codes = defaultdict(int)
    for case, changes in differences.items():
        plane = int(case.removeprefix("init_"))
        for coord in changes:
            codes[coord] |= 1 << plane
    recovered = defaultdict(dict)
    for (frame, word, bit), code in codes.items():
        tile = owners.get((int(frame, 16), word))
        index = code - 1
        if tile is None or not 0 <= index < FF_SLOTS or index in recovered[tile]:
            raise ValueError(f"Unexpected reset field at {position((frame, word, bit))}")
        geometry = tiles[tile]["geometry"]
        active = int((frame, word, bit) not in baseline)
        recovered[tile][index] = int(frame, 16) - geometry.base_address, word - geometry.offset, bit, active

    templates = {}
    disagreements = []
    for name, tile in tiles.items():
        roles = recovered[name]
        if set(roles) != set(range(FF_SLOTS)):
            raise ValueError(f"Some FF reset roles are missing at {name}")
        encoded = {str(index): relative_text(role) for index, role in sorted(roles.items())}
        if templates.setdefault(tile["type"], encoded) != encoded:
            raise ValueError(f"Recovered reset roles disagree within tile type {tile['type']}")
        info = grid.gridinfo_at_tilename(name)
        mapper = grid.get_tile_segbits_at_tilename(name)
        geometry = tile["geometry"]
        for index, (minor, word, bit, active) in roles.items():
            site, bel = tile["slots"][index]
            feature = f"{tile['type']}.{info.sites[site]}_X{index // len(BELS)}.{bel}.ZRST"
            expected = geometry.base_address + minor, (geometry.offset + word) * 32 + bit, not active
            try:
                actual = [tuple(row) for _, row in mapper.feature_to_bits(info.bits, feature)]
            except KeyError:
                actual = []
            if actual != [expected]:
                disagreements.append({"tile": name, "feature": feature, "observed": expected})
    return templates, disagreements


def save_or_check(path, contents, prepare):
    if prepare and not path.exists():
        path.write_text(contents)
    elif path.read_text() != contents:
        raise ValueError(f"Inputs or recorded predictions changed in {path}")


def digest_positions(coords):
    return sha256("".join(position(coord) + "\n" for coord in sorted(coords)).encode()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "extract", "verify"))
    parser.add_argument("bank", type=Path, help="Previously routed FF INIT fixture directory")
    parser.add_argument("run", type=Path, help="Reset experiment directory")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    transfer = args.model is not None
    if (args.phase == "extract" and transfer) or (args.phase == "verify" and not transfer):
        parser.error("Only the transfer verification uses an extraction model")
    part_root = xc7target.database(args.openxc7)
    part = part_root / PART / "part.yaml"
    grid = Database(str(part_root), PART).grid()
    request, patterns, tiles, sites = read_bank(args.bank, grid)
    with (args.bank / "placements.tsv").open() as source:
        names = {row["cell"]: {"slot": int(row["slot"]), "tile": row["tile"]}
                 for row in csv.DictReader(source, delimiter="\t")}
    cases = mutation_plan(names, patterns, request["seed"], transfer)
    plan = "case\tset_cell\n" + "".join(f"{case}\t{name}\n" for case, selected in cases.items()
                                         for name in names if name in selected)
    preparing = args.phase == "prepare"
    if preparing:
        args.run.mkdir(exist_ok=True)
    save_or_check(args.run / "reset-plan.tsv", plan, preparing)
    zero = args.bank / "zero.bit"
    driver = Path(__file__).with_name("ff_reset_bank_sweep.tcl")
    evidence = {
        "part": PART, "vivado": "2026.2", "vivado_build": "6713330",
        "scope": "Synchronous reset and set value at fixed FF BELs with fixed per-net physical PIPs",
        "positions": len(names), "tested_sites": sorted(sites), "reset_values": [0, 1],
        "checkpoint_sha256": digest(args.bank / "bank.dcp"), "reference_sha256": digest(zero),
        "requested_sha256": digest(args.bank / "requested.json"),
        "frame_decoder_part_yaml_sha256": digest(part), "driver_sha256": digest(driver),
        "reset_plan_sha256": digest(args.run / "reset-plan.tsv"),
    }
    if transfer:
        model = json.loads(args.model.read_text())
        if model["status"] != "controlled-ff-reset-extracted":
            raise ValueError("Expected an extracted FF reset model")
        templates = model["templates"]
        # The templates are tile-relative, so a model extracted on another part can predict this one
        # when it covers every tile type in the bank.
        missing = {entry["type"] for entry in tiles.values()} - templates.keys()
        if missing:
            raise ValueError(f"The FF reset model has no templates for {sorted(missing)}")
        mapped = mapped_positions(names, tiles, templates)
        evidence["model_sha256"] = digest(args.model)
        if model["part"] != PART:
            evidence["model_part"] = model["part"]
        evidence["predicted_changes"] = {
            case: digest_positions(mapped[name][0] for name in selected)
            for case, selected in cases.items()
        }
    marker = args.run / "prediction.json"
    save_or_check(marker, json.dumps(evidence, indent=2, sort_keys=True) + "\n", preparing)
    if preparing:
        print(f"Prepared {len(cases)} cases across {len(names)} reset controls")
        return

    results = args.run / "results.tsv"
    with results.open() as source:
        rows = list(csv.DictReader(source, delimiter="\t"))
    measured = [(item["case"], int(item["set_cells"])) for item in rows]
    if measured != [(case, len(selected)) for case, selected in cases.items()]:
        raise ValueError("Vivado did not complete the requested reset cases")
    bitread = args.openxc7 / "bin/bitread"
    baseline = decode_bits(bitread, part, zero)
    routes = {}
    hashes = {}
    differences = {}
    for case in cases:
        stream = args.run / f"{case}.bit"
        differences[case] = baseline ^ decode_bits(bitread, part, stream)
        routes[case] = route_counts(args.run / f"{case}-route.rpt")
        hashes[case] = digest(stream)
    if not transfer:
        templates, gaps = extract(tiles, grid, baseline, {name: bits for name, bits in differences.items()
                                                         if name != "held_out"})
        mapped = mapped_positions(names, tiles, templates)
        evidence.update(templates=templates, project_xray_differences=gaps)
    for coord, active in mapped.values():
        if (coord in baseline) == active:
            raise ValueError(f"The reference reset value disagrees at {position(coord)}")
    for case, selected in cases.items():
        expected = {mapped[name][0] for name in selected}
        residual = expected ^ differences[case]
        if residual:
            raise ValueError(f"{case} has {len(residual)} unexplained frame changes, including "
                             f"{position(min(residual))}")
        print(f"{case} matched all decoded frame data")
    evidence.update(
        status="controlled-ff-reset-transferred" if transfer else "controlled-ff-reset-extracted",
        held_out_result="exact-decoded-frame-data-match",
        controlled_frame_masks=compact_masks({coord for coord, _ in mapped.values()}),
        bitstreams_sha256=hashes, route_counts=routes, prediction_sha256=digest(marker),
        vivado_elapsed_seconds={item["case"]: int(item["elapsed_s"]) for item in rows},
    )
    output = args.run / "ff-reset-verification.json"
    output.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
    print(f"Verified {len(mapped)} reset positions")


if __name__ == "__main__":
    main()
