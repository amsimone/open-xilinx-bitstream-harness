#!/usr/bin/env python3
"""Collect the frame positions that Vivado designs confirm at their own place, for inventory-device.py --position-evidence (XC7_PART).

A position counts if a row predicts it from the design and the bitstream agrees with the whole row:
  routes      every routed pip that has a row
  supplement  the rows, pads and block attributes that verify_supplement.py expects from the settings
  contents    block RAM contents, look-up tables and registers of the designs of check_contents.py
The rows of field_supplement.py came from designs, so they count only in the folders given with --sealed, whose rules were saved before
Vivado ran, and only if the saved rule is the rule of today. The rows of the pinned database came from elsewhere and count in every folder. A design with a failed prediction of any
kind confirms nothing. The output has one line per frame word: the positions confirmed set, those confirmed clear, and all positions that
any design sets, explained or not, with the failed designs included.
"""

import argparse
from collections import Counter, defaultdict
import copy
import gzip
import json
from pathlib import Path

from account_set_positions import tables
from check_contents import expected
from check_routes import PIP, pip_rows, selecting
from field_supplement import TRANSCEIVER_FIELDS, add_columns, attribute_positions, borrow, dsp_positions, extend, middle, parse, ROWS
from pad_model import check_pads
from slicem_wide_ram import digest, json_text, read_stream
from verify_supplement import check_design
from verify_upstream_update import database
import xc7target


def route_positions(grid, rows, have, pips, bare):
    """(set, clear, pips without agreement) of all routed pips that have a row."""
    ones, zeros, missing, used = set(), set(), [], defaultdict(set)
    for tile, source, both, target in (match.groups() for match in PIP.finditer(pips)):
        used[tile].add((target, source, bool(both)))
    for tile, pairs in used.items():
        area = grid.get(tile, {}).get("bits", {}).get("CLB_IO_CLK")
        if not area or area.get("alias"):
            continue
        table, base, start = rows.get(grid[tile]["type"], {}), int(area["baseaddr"], 16), area["offset"] * 32
        for target, source, both in pairs:
            options = [table[pair] for pair in ((target, source), (source, target))[:1 + both] if pair in table]
            for wanted, clear in options:
                on, off = ({(base + m, start + b) for m, b in part} for part in (wanted, clear))
                if on <= have and not off & have:
                    ones |= on
                    zeros |= off
                    break
            else:
                # The pinned database has only one direction of some two-way pips, and the design may use the other.
                if len(options) == 1 + both:
                    missing.append(f"{tile} {target}.{source}")
    return ones, zeros, missing


def supplement_positions(grid, tile_of, folder, bits, have, rows, saved):
    """(set, clear, problems) of everything that verify_supplement.py predicts."""
    found = check_design(grid, tile_of, folder, bits, rows)
    problems = [key for key in ("residual", "wrong", "packets") if found[key]] + (["features"] if found["want"] != found["got"] else [])
    ones, zeros = set(), set()
    for tile, feature in found["want"]:
        area = grid[tile]["bits"]["CLB_IO_CLK"]
        alias = area.get("alias")
        kind, shift = (alias["type"], alias["start_offset"] * 32) if alias else (grid[tile]["type"], 0)
        if saved["rows"].get(kind, {}).get(feature) != ROWS[kind][feature]:
            continue
        for part, result in zip(parse(ROWS[kind][feature]), (ones, zeros)):
            result |= {(int(area["baseaddr"], 16) + m, area["offset"] * 32 + b - shift) for m, b in part}
    choices = json.loads((folder / "choices.json").read_text())
    same = lambda *names: all(saved["sources_sha256"].get(name) == digest(Path(__file__).with_name(name)) for name in names)
    if same("pad_fields.json", "pad_model.py"):
        ones |= set(check_pads(grid, tile_of, choices, have)[1]) & have
    placed = {line.split("\t")[0]: line.split("\t")[2] for line in (folder / "reference-cells.tsv").read_text().splitlines()}
    for name, settings in choices.items():
        dsp = settings.get("primitive") == "DSP48E1"
        if settings.get("primitive") not in TRANSCEIVER_FIELDS and not dsp or not same("dsp_fields.json" if dsp else "transceiver_fields.json"):
            continue
        tile = tile_of[placed[name]]
        area = grid[tile]["bits"]["CLB_IO_CLK"]
        owned, wanted = dsp_positions(settings, int(placed[name].rsplit("Y", 1)[1]) % 2) if dsp else attribute_positions(settings["primitive"], settings)
        for position in owned:
            minor, bit = map(int, (middle(position) if "_MID_" in grid[tile]["type"] else position).split("_"))
            (ones if position in wanted else zeros).add((int(area["baseaddr"], 16) + minor, area["offset"] * 32 + bit))
    return ones, zeros, problems


def content_positions(grid, tile_of, folder, have, rows):
    table = {(kind, block, row[0].split(".", 1)[1]): row for kind, blocks in rows.items() for block, features in blocks.items() for row in features}
    placed = {fields[0]: fields[1:] for fields in (line.split("\t") for line in (folder / "reference-cells.tsv").read_text().splitlines())}
    ones, zeros, wrong = set(), set(), []
    for tile, block, row, wanted in expected(json.loads((folder / "contents.json").read_text()), placed, tile_of, grid):
        entry, area = table.get((grid[tile]["type"], block, row)), grid[tile]["bits"][block]
        if not entry:
            continue
        on, off = ({(int(area["baseaddr"], 16) + m, area["offset"] * 32 + b) for m, b in part} for part in entry[1:])
        if (on <= have and not off & have) != wanted:
            wrong.append(f"{tile} {row}")
        elif wanted:
            ones |= on
            zeros |= off
        elif len(on) == 1 and not off:
            zeros |= on
    return ones, zeros, wrong


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("output", type=Path, help="folder for positions.tsv.gz and evidence.json")
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--sealed", type=Path, nargs="*", default=[], help="runs of verify_supplement.py prepare")
    parser.add_argument("--routes", type=Path, nargs="*", default=[], help="runs of any other designs")
    parser.add_argument("--bare", type=Path, nargs="*", default=[], help="runs of force_routes.tcl")
    parser.add_argument("--contents", type=Path, nargs="*", default=[], help="runs of check_contents.py")
    args = parser.parse_args()
    family, layout = xc7target.family(), xc7target.part_yaml(args.openxc7)
    grid = json.loads(database(args.repository, args.revision, f"{xc7target.fabric(args.openxc7)}/tilegrid.json", family))
    kinds = {t["type"] for t in grid.values()} | {a["alias"]["type"] for t in grid.values() for a in t["bits"].values() if "alias" in a}
    pinned = tables(args.repository, args.revision, kinds, family)
    tile_of = {site: name for name, tile in grid.items() for site in tile["sites"]}
    plain = pip_rows(pinned)
    full, wide = copy.deepcopy(pinned), copy.deepcopy(grid)
    if family != "artix7":
        borrow(full, tables(args.repository, args.revision, kinds | {"MONITOR_BOT"}, "artix7"))
    add_columns(wide)
    extend(full)
    extended, bare = pip_rows(full), {kind: selecting(table) for kind, table in plain.items()}
    # A row that the supplement replaces is wrong in the database.
    for kind, table in plain.items():
        for pair in [pair for pair, tokens in table.items() if extended.get(kind, {}).get(pair) != tokens]:
            del table[pair]
            bare[kind].pop(pair, None)
    wide_sites = {site: name for name, tile in wide.items() for site in tile["sites"]}
    evidence, report, seen = {"set": defaultdict(int), "clear": defaultdict(int), "observed": defaultdict(int)}, {}, set()
    for role in ("sealed", "contents", "routes", "bare"):
        for run in getattr(args, role):
            if role == "sealed":
                saved = json.loads((run / "predictions.json").read_text())
                if saved["part"] != xc7target.PART:
                    raise SystemExit(f"{run} is for another part")
                # Pip rows of the supplement that this run did not know yet do not count in it.
                known = {kind: {pair: tokens for pair, tokens in table.items() if plain.get(kind, {}).get(pair) == tokens or saved["rows"].get(kind, {}).get(".".join(pair)) == ROWS.get(kind, {}).get(".".join(pair), 0)}
                         for kind, table in extended.items()}
            for stream in sorted(run.glob("*/reference.bit")):
                folder, name = stream.parent, digest(stream)
                if name in seen:
                    continue
                seen.add(name)
                bits = read_stream(args.openxc7, layout, stream)
                have = {(int(frame, 16), word * 32 + bit) for frame, word, bit in bits}
                for frame, position in have:
                    evidence["observed"][frame, position // 32] |= 1 << position % 32
                pips = folder / "reference-pips.tsv"
                parts, problems = {}, {}
                parts["routes"] = route_positions(grid, known if role == "sealed" else bare if role == "bare" else plain, have, pips.read_text() if pips.exists() else "", role == "bare")
                if role == "sealed":
                    if saved["designs_sha256"].get(folder.name) != digest(folder / "probe.v"):
                        raise SystemExit(f"{folder} was built from another source")
                    parts["supplement"] = supplement_positions(wide, wide_sites, folder, bits, have, full, saved)
                if role == "contents":
                    parts["contents"] = content_positions(grid, tile_of, folder, have, pinned)
                problems = {key: part[2][:5] for key, part in parts.items() if part[2]}
                counts = {key: [len(part[0]), len(part[1])] for key, part in parts.items()}
                report[f"{run.name}/{folder.name}"] = {"bitstream_sha256": name, "role": role, "positions": counts, **({"failed": problems} if problems else {})}
                if problems:
                    print("not counted:", run.name, folder.name, problems, flush=True)
                    continue
                for ones, zeros, _ in parts.values():
                    if ones - have or zeros & have:
                        raise SystemExit(f"{folder}: a confirmed position disagrees with the bitstream")
                    for key, spots in (("set", ones), ("clear", zeros)):
                        for frame, position in spots:
                            evidence[key][frame, position // 32] |= 1 << position % 32
        print(role, len(report), {key: sum(map(int.bit_count, masks.values())) for key, masks in evidence.items()}, flush=True)
    args.output.mkdir()
    with gzip.GzipFile(args.output / "positions.tsv.gz", "wb", mtime=0) as stream:
        stream.write(b"frame\tword\tset\tclear\tobserved\n")
        for frame, word in sorted(set().union(*evidence.values())):
            stream.write("\t".join([f"{frame:08x}", str(word), *(f"{masks.get((frame, word), 0):08x}" for masks in evidence.values())]).encode() + b"\n")
    (args.output / "evidence.json").write_text(json_text({
        "part": xc7target.PART, "database_revision": args.revision, "positions_sha256": digest(args.output / "positions.tsv.gz"), "script_sha256": digest(Path(__file__)), "designs": report,
        "status": "held-out-rows-matched", "counts": {key: sum(map(int.bit_count, masks.values())) for key, masks in evidence.items()}}))


if __name__ == "__main__":
    main()
