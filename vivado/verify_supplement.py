#!/usr/bin/env python3
"""Check field_supplement.py on random designs of a 7-series part (XC7_PART).

prepare saves the rules and the designs before Vivado runs. verify then requires, for every design, that the database plus
the supplement explain every set position, that every expected supplementary feature is present, and that no other
supplementary feature matches. Expected features come from the design settings, the placement and the routed pips.
"""

import argparse
from collections import Counter
import json
from pathlib import Path

from account_set_positions import account, tables
from compare_fasm_replay import route_counts
from field_supplement import ROWS, add_columns, cell_features, column_features, extend, io_features, mirrored_clocks, parse, pip_features, set_positions
from generate_hard_block_probes import FAMILIES, write_design
from slicem_wide_ram import TOOL, digest, json_text, read_stream
from verify_icap_sites import provenance
from verify_ram_reference import compact_masks
from verify_upstream_update import database
import xc7target

HERE = Path(__file__).resolve().parent
SOURCES = ("field_supplement.py", "phaser_fields.json", "generate_hard_block_probes.py", "generate_io_logic_probes.py", "generate_unmapped_probes.py", "random_probe.tcl")


def expected_features(grid, tile_of, folder):
    choices, pips = json.loads((folder / "choices.json").read_text()), (folder / "reference-pips.tsv").read_text()
    result = pip_features(pips) | column_features(grid, pips)
    for tile, value in grid.items():
        if "IOI3" in value["type"]:
            alias = value["bits"].get("CLB_IO_CLK", {}).get("alias")
            if tile + "/" in pips:
                result |= mirrored_clocks(alias["type"] if alias else value["type"], tile, pips)
    placed = {line.split("\t")[0]: line.split("\t")[2] for line in (folder / "reference-cells.tsv").read_text().splitlines()}
    for name, settings in choices.items():
        if "role" in settings:
            clock = settings["role"] == "clock manager"
            site = name if clock else name.replace("IOB", "ILOGIC")
            features = io_features(settings, name)
            tile = next(t for t, v in grid.items() if v["type"].startswith("HCLK_CMT") and v["type"] in ROWS and v["bits"]["CLB_IO_CLK"]["baseaddr"] == grid[tile_of[site]]["bits"]["CLB_IO_CLK"]["baseaddr"]) if clock else tile_of[site]
        else:
            tile = tile_of.get(placed.get(name))
            if tile is None:
                raise ValueError(f"{folder.name}: {name} was not placed")
            alias = grid[tile]["bits"].get("CLB_IO_CLK", {}).get("alias")
            features = cell_features(alias["type"] if alias else grid[tile]["type"], placed[name], settings)
        result |= {(tile, feature) for feature in features}
    return result


def present_features(grid, bits):
    have = {(int(frame, 16), word * 32 + bit) for frame, word, bit in bits}
    result = set()
    for tile, value in grid.items():
        area = value["bits"].get("CLB_IO_CLK")
        if not area:
            continue
        alias = area.get("alias")
        kind, shift = (alias["type"], alias["start_offset"] * 32) if alias else (value["type"], 0)
        base, start, end = int(area["baseaddr"], 16), area["offset"] * 32, (area["offset"] + area["words"]) * 32
        for name, tokens in ROWS.get(kind, {}).items():
            wanted, clear = parse(tokens)
            spots = [(base + m, start + b - shift) for m, b in wanted]
            if all(start <= b < end and (f, b) in have for f, b in spots) and not any((base + m, start + b - shift) in have for m, b in clear):
                result.add((tile, name))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("phase", choices=("prepare", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--families", nargs="+", default=[name for name in FAMILIES if name != "phybase"] + ["io"])
    parser.add_argument("--seeds", type=int, nargs="+", default=[100, 101, 102, 103])
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    family, fabric, layout = xc7target.family(), xc7target.fabric(args.openxc7), xc7target.part_yaml(args.openxc7)
    plan = {"part": xc7target.PART, "database_revision": args.revision, "rows": ROWS, "sources_sha256": {name: digest(HERE / name) for name in SOURCES}}
    saved = args.run / "predictions.json"
    if args.phase == "prepare":
        args.run.mkdir()
        pins = database(args.repository, args.revision, f"{xc7target.PART}/package_pins.csv", family)
        for name in args.families:
            for seed in args.seeds:
                write_design(args.run / f"{name}-{seed}", name, seed, xc7target.PART, pins)
        plan["designs_sha256"] = {path.parent.name: digest(path) for path in sorted(args.run.glob("*/probe.v"))}
        saved.write_text(json_text(plan))
        return
    prediction = json.loads(saved.read_text())
    if {k: v for k, v in prediction.items() if k != "designs_sha256"} != json.loads(json_text(plan)):
        raise ValueError("The rules or their sources changed after the designs were prepared")
    grid = json.loads(database(args.repository, args.revision, f"{fabric}/tilegrid.json", family))
    kinds = {t["type"] for t in grid.values()} | {a["alias"]["type"] for t in grid.values() for a in t["bits"].values() if "alias" in a}
    rows = tables(args.repository, args.revision, kinds, family)
    add_columns(grid)
    extend(rows)
    tile_of = {site: name for name, tile in grid.items() for site in tile["sites"]}
    designs, failed, unbuilt, times, positions = {}, [], [], Counter(), set()
    for name, source in prediction["designs_sha256"].items():
        folder = args.run / name
        if digest(folder / "probe.v") != source or "SW Build 6713330 " not in (folder / "native.log").read_text():
            raise ValueError(f"{name} was built from another source or Vivado")
        if not (folder / "reference.bit").exists():
            unbuilt.append(name)
            continue
        bits = read_stream(args.openxc7, layout, folder / "reference.bit")
        total, residual, owners = account(bits, grid, rows)
        want, got = expected_features(grid, tile_of, folder), present_features(grid, bits)
        if residual or want != got:
            failed.append(name)
        times.update(f"{(grid[tile]['bits']['CLB_IO_CLK'].get('alias') or grid[tile])['type']}.{feature}" for tile, feature in want & got)
        positions |= set().union(*(set_positions(grid, tile, feature) for tile, feature in want))
        designs[name] = {"set_positions": total, "supplementary_features": len(want), "bitstream_sha256": digest(folder / "reference.bit"),
                         "unexplained": sorted(f"{f:08x}_{b // 32:03d}_{b % 32:02d} {owners[f, b][0][0] if owners[f, b] else ''}" for f, b in residual),
                         "missing": sorted(map(".".join, want - got)), "unexpected": sorted(map(".".join, got - want)), "route_counts": route_counts(folder / "reference-route.rpt")}
    print(json_text({**TOOL, "part": xc7target.PART, "status": "supplement-differs" if failed else "supplement-verified", "database_revision": args.revision,
                     "scope": "Every set position of random designs is explained by the database plus these rows, and each row matches exactly where expected. Vivado bitstreams only.",
                     "rows": ROWS, "times_verified": dict(sorted(times.items())), "sources_sha256": plan["sources_sha256"], "predictions_sha256": digest(saved),
                     **provenance(args.openxc7, layout), "failed": failed, "not_built_by_vivado": unbuilt, "designs": designs,
                     "controlled_frame_masks": compact_masks({(f"{f:08x}", b // 32, b % 32) for f, b in positions})}), end="")


if __name__ == "__main__":
    main()
