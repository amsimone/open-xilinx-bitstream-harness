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
from configuration_model import design_registers, packets as predicted_packets
from configuration_packets import packets as read_packets
from field_supplement import (ROWS, TRANSCEIVER_FIELDS, add_columns, attribute_positions, borrow, cell_features, backbone_features, column_features, compensation_features, dsp_positions, extend, io_features, middle, mirrored_clocks, parse, pip_features,
                              set_positions, transceiver_features)
from generate_clock_manager_probes import generate as write_manager
from generate_device_block_probes import FAMILIES as DEVICE, write_design as write_device
from generate_fabric_probes import FAMILIES as FABRIC, write_design as write_fabric
from generate_hard_block_probes import FAMILIES, write_design
from generate_packing_probes import generate as write_packing
from generate_reach_probes import FAMILIES as REACH, write_design as write_reach
from generate_tied_dsp_probes import generate as write_tied
from generate_transceiver_probes import FAMILIES as TRANSCEIVERS, write_design as write_transceiver
from pad_model import check_pads
from slicem_wide_ram import TOOL, digest, json_text, read_stream
from verify_icap_sites import provenance
from verify_ram_reference import compact_masks
from verify_upstream_update import database
import xc7target

HERE = Path(__file__).resolve().parent
SOURCES = ("field_supplement.py", "pad_model.py", "pad_fields.json", "dsp_fields.json", "configuration_model.py", "generate_fabric_probes.py", "generate_packing_probes.py", "generate_tied_dsp_probes.py", "generate_reach_probes.py", "generate_clock_manager_probes.py", "phaser_fields.json", "transceiver_fields.json", "generate_transceiver_probes.py", "generate_device_block_probes.py", "generate_hard_block_probes.py", "generate_io_logic_probes.py", "generate_unmapped_probes.py", "random_probe.tcl")


def expected_features(grid, tile_of, folder):
    choices, pips = json.loads((folder / "choices.json").read_text()), (folder / "reference-pips.tsv").read_text()
    result = pip_features(pips) | column_features(grid, pips) | backbone_features(grid, pips) | transceiver_features(grid, choices, pips)
    for tile, value in grid.items():
        if "IOI3" in value["type"]:
            alias = value["bits"].get("CLB_IO_CLK", {}).get("alias")
            if tile + "/" in pips:
                half = (0 if alias["start_offset"] else 1) if alias else None
                result |= mirrored_clocks(alias["type"] if alias else value["type"], tile, pips, half)
    placed = {line.split("\t")[0]: line.split("\t")[2] for line in (folder / "reference-cells.tsv").read_text().splitlines()}
    managers = {placed[name]: settings for name, settings in choices.items() if settings.get("primitive") in ("MMCME2_ADV", "PLLE2_ADV")}
    result |= compensation_features(grid, {site: settings | choices.get(site, {}) for site, settings in managers.items()}, set(placed.values()), pips)
    result |= {(tile_of[settings["site"]], "DIFF.DQS_BIAS") for settings in choices.values() if settings.get("DQS_BIAS") == "TRUE"}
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
            for pad in settings.get("pads", ()):
                result.add((tile_of[pad], f"IOB_Y{int(pad.rsplit('Y', 1)[1]) % 2}.XADC_AUXILIARY_INPUT"))
            features = cell_features(alias["type"] if alias else grid[tile]["type"], placed[name], settings)
        result |= {(tile, feature) for feature in features}
    return result


def wrong_attributes(grid, tile_of, folder, bits):
    """Transceiver, PCIe and DSP attribute positions that differ from the settings, and how many were compared."""
    have, wrong, compared = {(int(frame, 16), word * 32 + bit) for frame, word, bit in bits}, [], 0
    placed = {line.split("\t")[0]: line.split("\t")[2] for line in (folder / "reference-cells.tsv").read_text().splitlines()}
    for name, settings in json.loads((folder / "choices.json").read_text()).items():
        dsp = settings.get("primitive") == "DSP48E1"
        if settings.get("primitive") not in TRANSCEIVER_FIELDS and not dsp:
            continue
        area = grid[tile_of[placed[name]]]["bits"]["CLB_IO_CLK"]
        owned, wanted = dsp_positions(settings, int(placed[name].rsplit("Y", 1)[1]) % 2) if dsp else attribute_positions(settings["primitive"], settings)
        compared += len(owned)
        for position in sorted(owned):
            minor, bit = map(int, (middle(position) if "_MID_" in grid[tile_of[placed[name]]]["type"] else position).split("_"))
            if ((int(area["baseaddr"], 16) + minor, area["offset"] * 32 + bit) in have) != (position in wanted):
                wrong.append(f"{name} {position}")
    return wrong, compared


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


def wrong_packets(choices, placed, path):
    """Configuration packets that differ from the model for default options and this design."""
    real = read_packets(path.read_bytes())
    idcode = int(next(p[1] for p in real if p[0] == "IDCODE"), 16)
    words = int(next(p[1] for p in real if p[0] == "FDRI" and len(p) > 1).split()[0])
    want = predicted_packets({}, idcode, 0x40000000 if "ICAP_X0Y0" in placed else 0, "", words, design_registers(choices))
    return [f"{a} instead of {b}" for a, b in zip(real, want) if a != b] + ([f"{len(real)} packets instead of {len(want)}"] if len(real) != len(want) else [])


def check_design(grid, tile_of, folder, bits, rows):
    """All checks of one design: what the rows leave unexplained, features and positions that differ, and the packets."""
    choices, have = json.loads((folder / "choices.json").read_text()), {(int(frame, 16), word * 32 + bit) for frame, word, bit in bits}
    total, residual, owners = account(bits, grid, rows)
    pads, explained, banks = check_pads(grid, tile_of, choices, have)
    want, got = expected_features(grid, tile_of, folder) | banks, present_features(grid, bits)
    wrong, compared = wrong_attributes(grid, tile_of, folder, bits)
    placed = {line.split("\t")[2] for line in (folder / "reference-cells.tsv").read_text().splitlines()}
    count = sum("standard" in s for s in choices.values())
    return {"total": total, "residual": {spot for spot in residual if spot not in explained}, "owners": owners, "want": want, "got": got, "wrong": wrong + pads, "compared": compared, "pads": count,
            "packets": wrong_packets(choices, placed, folder / "reference.bit")}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("phase", choices=("prepare", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--families", nargs="+", help="default: every family of the part")
    parser.add_argument("--seeds", type=int, nargs="+", default=[100, 101, 102, 103])
    parser.add_argument("--vivado", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    family, fabric, layout = xc7target.family(), xc7target.fabric(args.openxc7), xc7target.part_yaml(args.openxc7)
    plan = {"part": xc7target.PART, "database_revision": args.revision, "rows": ROWS, "sources_sha256": {name: digest(HERE / name) for name in SOURCES}}
    saved = args.run / "predictions.json"
    zynq = xc7target.PART.startswith("xc7z")
    if args.phase == "prepare":
        names = args.families or [name for name in FAMILIES if name != "phybase"] + ["io", "xadc", "packing", "tied", "manager", *(name for name in REACH if name != "control"), *FABRIC] + (["ps"] if zynq else list(TRANSCEIVERS))
        if not args.vivado:
            raise SystemExit("prepare needs --vivado, the installation directory with data/verilog/src")
        args.run.mkdir()
        pins = database(args.repository, args.revision, f"{xc7target.PART}/package_pins.csv", family)
        grid = json.loads(database(args.repository, args.revision, f"{fabric}/tilegrid.json", family))
        for name in names:
            for seed in args.seeds:
                folder = args.run / f"{name}-{seed}"
                if name in TRANSCEIVERS:
                    write_transceiver(folder, name, seed, args.vivado / "data/verilog/src/unisims")
                elif name in DEVICE:
                    write_device(folder, name, seed, args.vivado / "data/verilog/src/unisim_comp.v", pins)
                elif name == "packing":
                    write_packing(folder, seed, pins)
                elif name == "tied":
                    write_tied(folder, seed)
                elif name == "manager":
                    write_manager(folder, seed, grid)
                elif name in REACH:
                    write_reach(folder, name, seed, grid, pins)
                elif name in FABRIC:
                    write_fabric(folder, name, seed, pins)
                else:
                    write_design(folder, name, seed, xc7target.PART, pins)
        plan["designs_sha256"] = {path.parent.name: digest(path) for path in sorted(args.run.glob("*/probe.v"))}
        saved.write_text(json_text(plan))
        return
    prediction = json.loads(saved.read_text())
    if {k: v for k, v in prediction.items() if k != "designs_sha256"} != json.loads(json_text(plan)):
        raise ValueError("The rules or their sources changed after the designs were prepared")
    grid = json.loads(database(args.repository, args.revision, f"{fabric}/tilegrid.json", family))
    kinds = {t["type"] for t in grid.values()} | {a["alias"]["type"] for t in grid.values() for a in t["bits"].values() if "alias" in a}
    rows = tables(args.repository, args.revision, kinds, family)
    if family != "artix7":
        borrow(rows, tables(args.repository, args.revision, kinds | {"MONITOR_BOT"}, "artix7"))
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
        found = check_design(grid, tile_of, folder, bits, rows)
        total, residual, owners, want, got, wrong, compared = (found[key] for key in ("total", "residual", "owners", "want", "got", "wrong", "compared"))
        if residual or want != got or wrong or found["packets"]:
            failed.append(name)
        times.update(f"{(grid[tile]['bits']['CLB_IO_CLK'].get('alias') or grid[tile])['type']}.{feature}" for tile, feature in want & got)
        positions |= set().union(*(set_positions(grid, tile, feature) for tile, feature in want))
        designs[name] = {"set_positions": total, "supplementary_features": len(want), "bitstream_sha256": digest(folder / "reference.bit"),
                         "unexplained": sorted(f"{f:08x}_{b // 32:03d}_{b % 32:02d} {owners[f, b][0][0] if owners[f, b] else ''}" for f, b in residual),
                         **({"attribute_positions": compared, "wrong_attributes": wrong} if compared or wrong else {}), **({"pads_compared": found["pads"]} if found["pads"] else {}), "wrong_packets": found["packets"], "missing": sorted(map(".".join, want - got)), "unexpected": sorted(map(".".join, got - want)), "route_counts": route_counts(folder / "reference-route.rpt")}
    print(json_text({**TOOL, "part": xc7target.PART, "status": "supplement-differs" if failed else "supplement-verified", "database_revision": args.revision,
                     "scope": "Every set position of random designs is explained by the database plus these rows, and each row matches exactly where expected. Vivado bitstreams only.",
                     "rows": ROWS, "times_verified": dict(sorted(times.items())), "sources_sha256": plan["sources_sha256"], "predictions_sha256": digest(saved),
                     **provenance(args.openxc7, layout), "failed": failed, "not_built_by_vivado": unbuilt, "designs": designs,
                     "controlled_frame_masks": compact_masks({(f"{f:08x}", b // 32, b % 32) for f, b in positions})}), end="")


if __name__ == "__main__":
    main()
