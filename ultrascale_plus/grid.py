#!/usr/bin/env python3
"""Place the tiles of an UltraScale+ part in its configuration frames.

build <tiles.tsv> <layout.json> <grid.json>    tiles.tsv comes from list_tiles.tcl, layout.json from frames.py list
compare <grid.json> <prjuray tilegrid.json>    check a grid against one of Project U-Ray

A frame covers the 60 CLB rows of a clock region. Counted in 16-bit halves, each CLB row has three. The rows below the
clock row take halves 0 to 89 and the rows above it 96 to 185. Halves 90 to 92 are the ECC and 93 to 95 belong to the clock row.
The configuration columns follow the tile columns from left to right. Interconnect columns are the ones with 76 frames, and
the tiles between two of them have the frame counts in FRAMES. A mismatch with the layout stops the program.
"""

from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys

# Tile types with their own column, and its number of frames. The first match counts.
FRAMES = [(r"INT", 76), (r"CLE[LM]_[LR]|CLEM", 16), (r"BRAM", 6), (r"DSP", 8), (r"URAM_URAM(_DELAY)?_FT", 9), (r"INT_INTF_[LR]_PCIE4", 4), (r"HDIO_(TOP|BOT)_RIGHT|CFG_CONFIG|CFGIO_IOB20|AMS", 10),
          (r"HPIO_(L|RIGHT)", 8), (r"XIPHY_BYTE_(L|RIGHT)", 4), (r"CMT_(L|RIGHT)", 12), (r"INT_INTF_(LEFT_TERM_IO_FT|RIGHT_TERM_IO|L_IO|L_CMT)", 4), (r"INT_INTF_LEFT_TERM_PSS", 16), (r"INT_INTF_R_TERM_GT", 4),
          (r"GTH_QUAD_RIGHT", 8)]
# Tile height in CLB rows. The clock row tiles stand apart.
HEIGHT = [(r"BRAM|DSP", 5), (r"URAM_URAM(_DELAY)?_FT|XIPHY_BYTE_(L|RIGHT)", 15), (r"HDIO_.*|HPIO_.*|CFGIO_IOB20|AMS", 30), (r"CMT_.*|GTH_QUAD_RIGHT|CFG_CONFIG|PCIE4_PCIE4_FT", 60)]
CLOCK_ROW = (93, 3)
# These tiles stand one tile column to the left of the one whose frames they use.
SHARED = r"RCLK_DSP_INTF_.*|RCLK_RCLK_URAM_INTF_L_FT|PCIE4_PCIE4_FT"


def lookup(table, kind, default=None):
    return next((value for pattern, value in table if re.fullmatch(pattern, kind)), default)


def build(tiles, layout):
    """{tile: {type, sites, grid position, clock region, bits: {block: {column address, frames, first half, halves}}}}"""
    rows = [line.split("\t") for line in tiles.read_text().splitlines()]
    kinds, columns = defaultdict(set), {}
    for _, kind, x, _, _, _ in rows:
        if (count := lookup(FRAMES, kind)) is not None:
            kinds[int(x)].add(count)
    for x, counts in kinds.items():
        if len(counts) != 1:
            raise SystemExit(f"Tile column {x} mixes frame counts {counts}")
    blocks = json.loads(layout.read_text())["frames_per_column"]
    expected = blocks["0"]["0"]
    if any(counts != expected for counts in blocks["0"].values()):
        raise SystemExit("The rows have different columns")
    found = [(x, min(counts)) for x, counts in sorted(kinds.items())]
    if [count for _, count in found] != expected:
        raise SystemExit(f"Columns do not line up: {[(i, a, b) for i, (a, b) in enumerate(zip(found, expected)) if a[1] != b][:3]}, {len(found)} and {len(expected)}")
    columns = {x: at for at, (x, _) in enumerate(found)}
    memory = {x: at for at, x in enumerate(sorted({int(row[2]) for row in rows if row[1] == "BRAM"}))}
    if len(memory) != len(blocks["1"]["0"]):
        raise SystemExit("The block RAM columns do not line up")
    result = {}
    for name, kind, x, y, region, sites in rows:
        tile = result[name] = {"type": kind, "grid_x": int(x), "grid_y": int(y), "clock_region": region, "sites": dict(site.split(":") for site in sites.split()), "bits": {}}
        at = int(x) + bool(re.fullmatch(SHARED, kind))
        if at not in columns:
            continue
        row = int(re.search(r"Y(\d+)$", name)[1])
        if kind.startswith("RCLK_"):
            first, count = CLOCK_ROW
        elif lookup(FRAMES, kind) is not None or re.fullmatch(SHARED, kind):
            height = lookup(HEIGHT, kind, 1)
            first, count = row % 60 * 3 + (6 if row % 60 >= 30 else 0), height * 3 if height < 60 else 186
        else:
            continue
        top = row // 60 << 18
        tile["bits"]["CLB_IO_CLK"] = {"address": top | columns[at] << 8, "frames": expected[columns[at]], "first": first, "halves": count}
        if kind == "BRAM":
            tile["bits"]["BLOCK_RAM"] = {"address": 1 << 24 | top | memory[int(x)] << 8, "frames": 256, "first": first, "halves": count}
    return result


def main():
    command, first, second, *rest = sys.argv[1:]
    if command == "build":
        grid = build(Path(first), Path(second))
        Path(rest[0]).write_text(json.dumps(grid, separators=(",", ":")) + "\n")
        print(len(grid), "tiles,", sum(bool(tile["bits"]) for tile in grid.values()), "with frames")
        return
    ours, theirs = (json.loads(Path(path).read_text()) for path in (first, second))
    same, different, absent = Counter(), defaultdict(list), defaultdict(list)
    for name in ours.keys() | theirs.keys():
        a = {block: (bits["address"], bits["frames"], bits["first"], bits["halves"]) for block, bits in ours.get(name, {"bits": {}})["bits"].items()}
        b = {block: (int(bits["baseaddr"], 16), bits["frames"], bits["offset"], bits["words"]) for block, bits in theirs.get(name, {"bits": {}})["bits"].items()}
        kind = (ours.get(name) or theirs[name])["type"]
        for block in a.keys() | b.keys():
            if block not in b:
                absent[kind].append(name)
            elif a.get(block) == b[block]:
                same[kind] += 1
            else:
                different[kind].append((name, a.get(block), b[block]))
    print("the same:", sum(same.values()), dict(same))
    print("different:", {kind: (len(items), items[0]) for kind, items in different.items()})
    print("only here:", {kind: len(items) for kind, items in absent.items()})


if __name__ == "__main__":
    main()
