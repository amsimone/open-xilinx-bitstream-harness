#!/usr/bin/env python3
"""Verify fields that Project X-Ray does not describe, on randomly mixed designs.

RULES was read from the designs of generate_unmapped_probes.py. prepare draws random mixtures and saves the complete set
of positions that each design must set beyond the database rows. verify requires exactly that set, so a missing
position, an extra one or a wrong site mapping all fail.
"""

import argparse
import json
from pathlib import Path
import random
import re

from account_set_positions import account, tables
from compare_fasm_replay import position, route_counts
from generate_unmapped_probes import HEAD, IN_SETTINGS, KEEP, OUT_SETTINGS, SITES, fifos
from slicem_wide_ram import PART, TOOL, digest, json_text, read_stream
from verify_icap_sites import provenance
from verify_ram_reference import compact_masks
from verify_upstream_update import database
import xc7target

HERE = Path(__file__).resolve().parent
REGION = {(0, 0): 0x400080, (0, 1): 0x80, (0, 2): 0x20080, (1, 0): 0x401500, (1, 1): 0x1500}
# Frame positions of FIFO index 0 to 3 in a clock region, relative to the site's first position.
FIFO_START = (0, 768, 1568, 2336)
FIFO = {"IN_FIFO": {"in_use": [(26, 542), (26, 545), (26, 570), (26, 573)], "ARRAY_MODE_4_X_8": [(26, 516)],
                    "ALMOST_FULL_VALUE_2": [(27, 542), (27, 544)], "ALMOST_EMPTY_VALUE_2": [(27, 570), (27, 572)]},
        "OUT_FIFO": {"in_use": [(26, 478), (26, 481), (26, 506), (26, 509)], "ARRAY_MODE_8_X_4": [(27, 452)],
                     "ALMOST_FULL_VALUE_2": [(27, 478), (27, 480)], "ALMOST_EMPTY_VALUE_2": [(27, 506), (27, 508)],
                     "OUTPUT_DISABLE": [(26, 449)]}}
# Tile-relative positions, in the notation of the Project X-Ray tile windows.
CLOCK = {"CLK_BUFG_R_FBG_OUT<n>": "26_(16n+14)", "CLK_HROW_CK_INT_0_0": "26_287", "CLK_HROW_CK_INT_0_1": "27_287",
         "CLK_HROW_CK_INT_1_0": "28_287", "CLK_HROW_CK_INT_1_1": "29_287", "STARTUPE2 GSR or GTS driven": "26_2200 26_2201 27_2199"}
RULES = {"fifo": FIFO, "fifo_start": FIFO_START, "clock": CLOCK}


def spot(frame, bit):
    return position((f"{frame:08x}", bit // 32, bit % 32))


def fifo_positions(kind, site, name):
    x, y = map(int, re.fullmatch(r"X(\d)Y(\d+)", site).groups())
    fields = ["in_use"]
    if name != "array":
        fields.append("ARRAY_MODE_4_X_8" if kind == "IN_FIFO" else "ARRAY_MODE_8_X_4")
    fields += {"empty": ["ALMOST_EMPTY_VALUE_2"], "full": ["ALMOST_FULL_VALUE_2"], "disable": ["OUTPUT_DISABLE"]}.get(name, [])
    return {spot(REGION[x, y // 4] + minor, bit + FIFO_START[y % 4]) for field in fields for minor, bit in FIFO[kind][field]}


def tile_position(grid, tile, token):
    minor, bit = map(int, token.split("_"))
    block = grid[tile]["bits"]["CLB_IO_CLK"]
    return spot(int(block["baseaddr"], 16) + minor, block["offset"] * 32 + bit)


def draw(seed):
    """One random design: its Verilog, what it contains, and the positions known before routing."""
    generator = random.Random(f"unmapped-{seed}")
    choices = {(kind, site): generator.choice(list(table)) for kind, table in (("IN_FIFO", IN_SETTINGS), ("OUT_FIFO", OUT_SETTINGS))
               for site in SITES if generator.random() < 0.6}
    expected = set().union(*(fifo_positions(kind, site, name) for (kind, site), name in choices.items()))
    body = [fifos(choices)]
    # Chains run downward here and upward in the calibration designs. Index 15 of each half was not calibrated.
    sources = sorted(i for i in range(2, 32) if i % 16 and generator.random() < 0.4) + ([15] if seed == 0 else []) + ([31] if seed == 1 else [])
    sources, used = sorted(set(sources)), {j for i in set(sources) for j in (i, i - 1)}
    body.append("    wire [31:0] chain;")
    for i in sorted(used):
        source = f"chain[{i + 1}]" if i + 1 in sources else f"state[{i}]"
        body.append(f'    {KEEP}, LOC = "BUFGCTRL_X0Y{i}" *) BUFG buffer_{i} (.I({source}), .O(chain[{i}]));')
        body.append(f'    {KEEP} *) FDRE load_{i} (.C(chain[{i}]), .CE(1\'b1), .R(1\'b0), .D(data));')
    rows = [f"X{x}Y{12 * r + generator.randrange(12)}" for x in (0, 1) for r in range(5) if generator.random() < 0.5]
    for i, site in enumerate(rows):
        body.append(f'    wire row_{i}; {KEEP}, LOC = "BUFHCE_{site}" *) BUFHCE row_buffer_{i} (.I(state[{5 * i + 7}]), .CE(1\'b1), .O(row_{i}));')
        body.append(f'    {KEEP} *) FDRE row_load_{i} (.C(row_{i}), .CE(1\'b1), .R(1\'b0), .D(data));')
    startup = ("GSR", "GTS", None)[seed % 3]
    pins = {"CLK": "1'b0", "GSR": "1'b0", "GTS": "1'b0", "KEYCLEARB": "1'b1", "PACK": "1'b0", "USRCCLKO": "1'b0", "USRCCLKTS": "1'b1",
            "USRDONEO": "state[9]", "USRDONETS": "1'b1"} | ({startup: "state[6]"} if startup else {})
    body.append(f"    {KEEP} *) STARTUPE2 target ({', '.join(f'.{k}({v})' for k, v in pins.items())});")
    meaning = {"fifo": {f"{k}_{s}": n for (k, s), n in choices.items()}, "bufg_sources": sources, "bufhce": rows, "startup": startup}
    return f"{HEAD}" + "\n".join(body) + "\n    assign led = state[63];\nendmodule\n", meaning, expected


def plan(repository, revision, seeds):
    grid = json.loads(database(repository, revision, "xc7a50t/tilegrid.json"))
    half = {name: next(tile for tile, v in grid.items() if v["type"] == f"CLK_BUFG_{name}_R") for name in ("BOT", "TOP")}
    center = next(tile for tile, v in grid.items() if v["type"] == "CFG_CENTER_MID")
    designs = {}
    for seed in range(seeds):
        _, meaning, expected = draw(seed)
        for i in meaning["bufg_sources"]:
            expected.add(tile_position(grid, half["TOP" if i > 15 else "BOT"], f"26_{16 * (i % 16) + 14}"))
        if meaning["startup"]:
            expected |= {tile_position(grid, center, token) for token in CLOCK["STARTUPE2 GSR or GTS driven"].split()}
        designs[f"mixed-{seed}"] = {**meaning, "expected": sorted(expected)}
    return json.loads(json_text({"part": PART, "database_revision": revision, "rules": RULES, "designs": designs, "drivers_sha256": {
        name: digest(HERE / name) for name in ("generate_unmapped_probes.py", "primitive_probe.tcl")}})), grid


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("phase", choices=("prepare", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--seeds", type=int, default=8)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    saved = args.run / "predictions.json"
    expected, grid = plan(args.repository, args.revision, args.seeds)
    if args.phase == "prepare":
        args.run.mkdir()
        saved.write_text(json_text(expected))
        for seed in range(args.seeds):
            folder = args.run / f"mixed-{seed}"
            folder.mkdir()
            (folder / "probe.v").write_text(draw(seed)[0])
        return
    if json.loads(saved.read_text()) != expected:
        raise ValueError("The predictions or the drivers changed")
    kinds = {tile["type"] for tile in grid.values()} | {area["alias"]["type"] for tile in grid.values() for area in tile["bits"].values() if "alias" in area}
    rows, layout = tables(args.repository, args.revision, kinds), xc7target.part_yaml(args.openxc7)
    designs, everything, failed, unbuilt = {}, set(), [], []
    for name, entry in expected["designs"].items():
        folder = args.run / name
        if "SW Build 6713330 " not in (folder / "native.log").read_text():
            raise ValueError(f"{name} was built with another Vivado")
        if not (folder / "reference.bit").exists():
            unbuilt.append(name)
            continue
        pips = (folder / "reference-pips.tsv").read_text()
        want = set(entry["expected"])
        inputs = sorted(set(re.findall(r"(CLK_HROW_\w+?_X\d+Y\d+)/\S*\.(CLK_HROW_CK_INT_\d_\d)->>", pips)))
        want |= {tile_position(grid, tile, CLOCK[wire]) for tile, wire in inputs}
        found = set(re.findall(r"CLK_BUFG_(BOT|TOP)_R_X\d+Y\d+/\S*?FBG_OUT(\d+)->>", pips))
        if found != {("TOP" if i > 15 else "BOT", str(i % 16)) for i in entry["bufg_sources"]}:
            raise ValueError(f"{name} does not use the planned BUFG chains: {sorted(found)}")
        total, residual, _ = account(read_stream(args.openxc7, layout, folder / "reference.bit"), grid, rows)
        got = {spot(frame, bit) for frame, bit in residual}
        everything |= got | want
        if got != want:
            failed.append(name)
        designs[name] = {"set_positions": total, "beyond_the_database": len(got), "missing": sorted(want - got), "extra": sorted(got - want),
                         "fabric_inputs": [f"{tile}/{wire}" for tile, wire in inputs], "route_counts": route_counts(folder / "reference-route.rpt"),
                         "bitstream_sha256": digest(folder / "reference.bit")}
    changed = {key for key in everything}
    print(json_text({**TOOL, "status": "bufg-fifo-startup-fields-verified" if not failed else "fields-differ", "database_revision": args.revision,
                     "scope": "IN_FIFO and OUT_FIFO settings, BUFG chains, fabric clocks of BUFHCEs, and driven GSR or GTS. Vivado bitstreams only.",
                     "rules": RULES, "regions": {f"X{x}Y{y}": f"{base:08x}" for (x, y), base in REGION.items()},
                     "predictions_sha256": digest(saved), "drivers_sha256": expected["drivers_sha256"], **provenance(args.openxc7, layout),
                     "failed": failed, "not_routed_by_vivado": unbuilt, "designs": {name: {**expected["designs"][name], **values} for name, values in designs.items()},
                     "controlled_frame_masks": compact_masks({(key[:8], int(key[9:12]), int(key[13:])) for key in changed})}), end="")


if __name__ == "__main__":
    main()
