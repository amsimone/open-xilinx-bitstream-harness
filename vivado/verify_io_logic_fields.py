#!/usr/bin/env python3
"""Verify I/O register, IDELAY clock and DRP write enable positions that Project X-Ray does not describe.

prepare draws random I/O logic designs with generate_io_logic_probes.py and saves the complete set of positions that each
must set beyond the database rows. verify requires exactly that set, so missing, extra and misplaced positions all fail.
"""

import argparse
import io
import json
from pathlib import Path
import re

from account_set_positions import account, tables
from compare_fasm_replay import route_counts
from generate_io_logic_probes import generate, read_pads
from slicem_wide_ram import PART, TOOL, digest, json_text, read_stream
from verify_icap_sites import provenance
from verify_ram_reference import compact_masks
from verify_unmapped_fields import spot
from verify_upstream_update import database
import xc7target

HERE = Path(__file__).resolve().parent
# minor_bit for the pin with an even site Y in a two-pin I/O tile. The odd pin uses (minor ^ 1)_(127 - bit).
IO = {"input flip-flop fed directly from the pad": "28_82 28_102 28_112 29_119", "input latch": "27_70", "output flip-flop": "33_113",
      "output latch": "32_110", "tristate flip-flop": "32_68", "tristate latch": "33_67",
      "IDELAYE2 IS_C_INVERTED with CINVCTRL_SEL FALSE": "34_88"}
# Tile-relative positions in HCLK_CMT and HCLK_CMT_L.
CMT = {"MMCME2_ADV DWE driven": "24_173", "PLLE2_ADV DWE driven": "25_173"}


def fields(choice):
    """The IO rules that apply to one pin."""
    latch = lambda register: register["type"].startswith("LD")
    result = []
    if choice.get("input") == "ff":
        if latch(choice["register"]):
            result.append("input latch")
        elif "IDELAYE2" not in choice:
            result.append("input flip-flop fed directly from the pad")
    if choice.get("output") == "ff":
        result += [f"{name} {'latch' if latch(choice[key]) else 'flip-flop'}" for key, name in (("o", "output"), ("t", "tristate")) if key in choice]
    delay = choice.get("IDELAYE2")
    if delay and delay["IS_C_INVERTED"] == "1'b1" and delay["CINVCTRL_SEL"] == "FALSE":
        result.append("IDELAYE2 IS_C_INVERTED with CINVCTRL_SEL FALSE")
    return result


def io_positions(grid, tile, site, names):
    block, odd = grid[tile]["bits"]["CLB_IO_CLK"], int(site.rsplit("Y", 1)[1]) % 2
    result = set()
    for token in " ".join(IO[name] for name in names).split():
        minor, bit = map(int, token.split("_"))
        if odd:
            minor, bit = minor ^ 1, 127 - bit
        elif "SING" in tile:
            bit -= 64
        result.add(spot(int(block["baseaddr"], 16) + minor, block["offset"] * 32 + bit))
    return result


def cmt_position(grid, site):
    kind = "MMCME2_ADV" if site.startswith("MMCM") else "PLLE2_ADV"
    column, row = map(int, re.search(r"X(\d)Y(\d)$", site).groups())
    tiles = sorted((tile for tile, value in grid.items() if value["type"] == ("HCLK_CMT_L" if column else "HCLK_CMT")), key=lambda tile: int(tile.rsplit("Y", 1)[1]))
    block = grid[tiles[row]]["bits"]["CLB_IO_CLK"]
    minor, bit = map(int, CMT[f"{kind} DWE driven"].split("_"))
    return spot(int(block["baseaddr"], 16) + minor, block["offset"] * 32 + bit)


def plan(repository, revision, seeds):
    grid = json.loads(database(repository, revision, "xc7a50t/tilegrid.json"))
    pads = read_pads(io.StringIO(database(repository, revision, f"{PART}/package_pins.csv")))
    designs, sources = {}, {}
    for seed in seeds:
        source, pins, choices = generate(seed, pads, seed % 4 == 3, managers=True)
        expected, applied = set(), {}
        for site, choice in choices.items():
            if choice["role"] == "clock manager":
                if choice["DWE"] == "fabric":
                    applied[site] = ["DWE driven"]
                    expected.add(cmt_position(grid, site))
            elif names := fields(choice):
                applied[site] = names
                expected |= io_positions(grid, choice["tile"], site, names)
        sources[f"io-{seed}"] = (source, pins, choices)
        designs[f"io-{seed}"] = {"sites": len(choices), "fields": applied, "expected": sorted(expected)}
    return json.loads(json_text({"part": PART, "database_revision": revision, "rules": {"io": IO, "cmt": CMT}, "designs": designs, "drivers_sha256": {
        name: digest(HERE / name) for name in ("generate_io_logic_probes.py", "primitive_probe.tcl")}})), grid, sources


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("phase", choices=("prepare", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--seeds", type=int, nargs="+", default=list(range(30, 42)))
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    saved = args.run / "predictions.json"
    expected, grid, sources = plan(args.repository, args.revision, args.seeds)
    if args.phase == "prepare":
        args.run.mkdir()
        saved.write_text(json_text(expected))
        for name, (source, pins, choices) in sources.items():
            folder = args.run / name
            folder.mkdir()
            (folder / "probe.v").write_text(source)
            (folder / "pins.xdc").write_text(pins)
            (folder / "choices.json").write_text(json.dumps(choices, indent=2) + "\n")
        return
    if json.loads(saved.read_text()) != expected:
        raise ValueError("The predictions or the drivers changed")
    kinds = {tile["type"] for tile in grid.values()} | {area["alias"]["type"] for tile in grid.values() for area in tile["bits"].values() if "alias" in area}
    rows, layout = tables(args.repository, args.revision, kinds), xc7target.part_yaml(args.openxc7)
    designs, everything, failed, unbuilt, covered = {}, set(), [], [], {}
    for name, entry in expected["designs"].items():
        folder = args.run / name
        if "SW Build 6713330 " not in (folder / "native.log").read_text() or (folder / "probe.v").read_text() != sources[name][0]:
            raise ValueError(f"{name} was built with another Vivado or source")
        if not (folder / "reference.bit").exists():
            unbuilt.append(name)
            continue
        want = set(entry["expected"])
        total, residual, _ = account(read_stream(args.openxc7, layout, folder / "reference.bit"), grid, rows)
        got = {spot(frame, bit) for frame, bit in residual}
        everything |= got | want
        if got != want:
            failed.append(name)
        for site, names in entry["fields"].items():
            for field in names:
                key = f"{site.split('_')[0]} {field}" if field == "DWE driven" else field
                covered[key] = covered.get(key, 0) + 1
        designs[name] = {**entry, "set_positions": total, "missing": sorted(want - got), "extra": sorted(got - want),
                         "route_counts": route_counts(folder / "reference-route.rpt"), "bitstream_sha256": digest(folder / "reference.bit")}
    print(json_text({**TOOL, "status": "fields-differ" if failed else "io-logic-fields-verified", "database_revision": args.revision,
                     "scope": "Registers and latches in I/O pins, inverted IDELAYE2 clocks, and MMCM and PLL DWE driven by the fabric. Vivado bitstreams only.",
                     "rules": expected["rules"], "odd_site_transform": "minor ^ 1, 127 - bit", "single_pin_tile_even_site": "bit - 64", "times_verified": covered,
                     "predictions_sha256": digest(saved), "drivers_sha256": expected["drivers_sha256"], **provenance(args.openxc7, layout),
                     "failed": failed, "not_routed_by_vivado": unbuilt, "designs": designs,
                     "controlled_frame_masks": compact_masks({(key[:8], int(key[9:12]), int(key[13:])) for key in everything})}), end="")


if __name__ == "__main__":
    main()
