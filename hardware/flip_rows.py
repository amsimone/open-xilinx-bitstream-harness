#!/usr/bin/env python3
"""Flip every setting bit of the hard blocks, one at a time, and see whether the chip answers differently.

plan <settings.json> <builds> <streams> <folder> --variants ...     one bitstream per round. A round flips one bit in every block
measure <layout.json> <runs> <folder> <report.json>                 load every round and compare with the answers of the unchanged bitstream

A bit that changes the answers is one that the bench can test, and a wrong value of it would have been found. The memory contents are
left out. plan needs the Python of the toolchain, measure needs pyftdi.
"""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1] / "vivado")]


def plan(args):
    from block_bits import Blocks
    from fasm_to_ledger import Rows
    from patch_routes import ledger
    from slicem_wide_ram import read_stream
    import xc7target
    rows, part = Rows(args.repository, args.revision, args.openxc7), xc7target.part_yaml(args.openxc7)
    blocks, settings, result = Blocks(rows), json.loads(args.paths[0].read_text()), []
    builds, streams, folder = args.paths[1:4]
    folder.mkdir(parents=True, exist_ok=True)
    for variant in args.variants:
        base = {(int(frame, 16), word * 32 + bit) for frame, word, bit in read_stream(args.openxc7, part, streams / f"{variant}.bin")}
        lists = {}
        for block, site, tile in (line.split("\t") for line in (builds / str(variant) / "cells.tsv").read_text().splitlines()):
            owned, _, _ = blocks.apply(tile, site, block, settings[variant][block])
            if block.endswith("_fifo"):
                tile = next(name for name, value in rows.grid.items() if value["type"] == "CMT_COLUMN" and site in value["sites"])
            names = {}
            for kind in rows.rows[rows.grid[tile]["type"]].values():
                for name in kind:
                    for at in rows.positions(tile, name) if len(name) < 200 else ():
                        if at in owned:
                            names.setdefault(at, []).append(name)
            keep = [at for at in sorted(owned) if not any(".INIT_" in n or ".INITP_" in n for n in names.get(at, []))]
            lists.setdefault("dsp" if block == "dsp2" else block, []).extend((block, at, names.get(at, [])) for at in keep)
        for k in range(max(map(len, lists.values()))):
            chosen = {block: entries[k] for block, entries in lists.items() if k < len(entries)}
            table, stream = folder / "one.tsv", folder / f"{variant}-{k}.bin"
            table.write_text(ledger(base ^ {at for _, at, _ in chosen.values()}))
            stream.unlink(missing_ok=True)
            subprocess.run([args.assembler, "assemble", "--crc", streams / "layout.txt", table, stream], check=True)
            result.append({"variant": variant, "stream": stream.name, "flips": {block: [entry[0], list(entry[1]), entry[2]] for block, entry in chosen.items()}, "was": {block: int(entry[1] in base) for block, entry in chosen.items()}})
        print(variant, {block: len(entries) for block, entries in lists.items()}, flush=True)
    (folder / "rounds.json").write_text(json.dumps(result) + "\n")


def measure(args):
    from block_bench import BLOCKS
    from jtag import Board
    from measure_bench import exchange, spans
    layout, runs, folder, report = args.paths
    where, rounds = spans(), json.loads((folder / "rounds.json").read_text())
    size, board, result, state = json.loads(layout.read_text())["width"], Board(), [], {}
    try:
        for variant in sorted({r["variant"] for r in rounds}):
            vectors = args.vectors(where, runs, variant, size)
            answers = []
            for _ in range(3):
                board.load((args.streams / f"{variant}.bin").read_bytes())
                answers.append(exchange(board, vectors, size))
            state[variant] = vectors, answers
        for entry in rounds:
            vectors, answers = state[entry["variant"]]
            board.load((folder / entry["stream"]).read_bytes())
            got = exchange(board, vectors, size)
            for block, (name, at, rows) in entry["flips"].items():
                parts = [where[b] for b in (("dsp", "dsp2") if block == "dsp" else (block,))]
                mask = sum(((1 << outs) - 1) << first for _, _, first, outs in parts)
                changed = 0
                for one, a, b, c in zip(got[1:], *(x[1:] for x in answers)):
                    stable = mask & ~(a ^ b) & ~(a ^ c)
                    changed += bin((one ^ a) & stable).count("1")
                result.append({"variant": entry["variant"], "block": name, "at": at, "rows": rows, "was": entry["was"][block], "changed": changed})
    finally:
        board.close()
    report.write_text(json.dumps(result) + "\n")
    for block in BLOCKS:
        mine = [r for r in result if r["block"] == block]
        if mine:
            print(f"{block:8} {len(mine)} flips, {sum(r['changed'] > 0 for r in mine)} change the answers")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("plan", "measure"))
    parser.add_argument("paths", type=Path, nargs=4)
    parser.add_argument("--variants", type=int, nargs="+")
    parser.add_argument("--streams", type=Path, help="the unchanged bitstreams, for measure")
    parser.add_argument("--assembler", type=Path)
    parser.add_argument("--repository", type=Path)
    parser.add_argument("--revision")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if args.action == "plan":
        plan(args)
    else:
        from measure_bench import vectors_of
        args.vectors = vectors_of
        measure(args)


if __name__ == "__main__":
    main()
