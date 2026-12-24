#!/usr/bin/env python3
"""Write an instrument with 32 random logic paths, each closed to a ring: ring_paths.py <folder> --seed <seed>

A path has 3 to 12 stages. A stage is a LUT with a random input pin, at a random distance from the one before, sometimes with idle
loads on its net or with a carry chain behind it. The period of ring i is twice the delay of its path, rise and fall together. Counting
and reading work as in ring_oscillators.py. paths.json lists the cells in order.
"""

import argparse
import json
from pathlib import Path
import random
import re

from ring_oscillators import instrument_source, constraints

RINGS = 32


def slices(grid):
    """{(x, y): kind} of the slices in the part of the chip that every ring may use."""
    result = {}
    for tile in json.loads(grid.read_text()).values():
        for site, kind in tile["sites"].items():
            place = re.fullmatch(r"SLICE_X(\d+)Y(\d+)", site)
            if place and int(place[1]) < 46 and 2 <= int(place[2]) < 98:
                result[int(place[1]), int(place[2])] = kind
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--seed", required=True)
    parser.add_argument("--grid", type=Path, required=True, help="tilegrid.json of the device")
    args = parser.parse_args()
    args.folder.mkdir(parents=True)
    r, free, body, record = random.Random(args.seed), slices(args.grid), [], []

    def take(near=None, reach=None):
        while True:
            x, y = r.choice(sorted(free)) if near is None else (near[0] + r.randint(-reach, reach), near[1] + r.randint(-2 * reach, 2 * reach))
            if free.pop((x, y), None):
                return x, y

    # The enable, the tap and the loads have their own slices, so no two cells compete for a pin.
    keep = '(* DONT_TOUCH = "TRUE", LOC = "SLICE_X{}Y{}"'
    lut = lambda kind, name, at, bel, pins, init, ports: body.append(f'    {keep.format(*at)}, BEL = "{bel}6LUT", LOCK_PINS = "{pins}" *) {kind} #(.INIT({init})) {name} ({ports});')
    for i in range(RINGS):
        at, count, cells = take(), r.randint(3, 12), []
        reach = r.choice([1, 2, 4, 8])
        for k in range(count):
            bel, source, target = r.choice("ABCD"), f"net[{16 * i + (k or count) - 1}]", f"net[{16 * i + k}]"
            carry = r.choice([0] * 5 + [1, 2, 4, 6]) if k else 0
            out = target
            if carry:
                for _ in range(200):
                    x, y = r.choice(sorted(free))
                    if abs(x - at[0]) <= 12 and all((x, y + n) in free for n in range(carry)) and (y // 50 == (y + carry - 1) // 50):
                        break
                else:
                    carry = 0
            if carry:
                at, bel, out = (x, y), "A", f"select_{i}_{k}"
                for n in range(carry):
                    free.pop((x, y + n))
                body.append(f"    wire {out}; wire [{4 * carry - 1}:0] chain_{i}_{k}; assign {target} = chain_{i}_{k}[{4 * carry - 1}];")
                for n in range(carry):
                    first = n == 0
                    body.append(f"    {keep.format(x, y + n)} *) CARRY4 carry_{i}_{k}_{n} (.CO(chain_{i}_{k}[{4 * n} +: 4]), .O(), .CI({'1' + chr(39) + 'b0' if first else f'chain_{i}_{k}[{4 * n - 1}]'}), .CYINIT(1'b{int(first)}), .DI(4'b0), .S({{3'b111, {out if first else '1' + chr(39) + 'b1'}}}));")
            elif k:
                at = take(at, reach) if r.random() < 0.9 else take(at, 14)
            a, b = r.sample(range(1, 7), 2)
            if k == 0:
                lut("LUT2", f"path_{i}_0", at, bel, f"I0:A{a}, I1:A{b}", "4'h7", f".O({out}), .I0({source}), .I1(on[{i}])")
            else:
                lut("LUT1", f"path_{i}_{k}", at, bel, f"I0:A{a}", "2'h2", f".O({out}), .I0({source})")
            loads = r.choice([0, 0, 0, 1, 3, 8])
            for n in range(loads):
                lut("LUT1", f"load_{i}_{k}_{n}", take(at, 6), r.choice("ABCD"), f"I0:A{r.randint(1, 6)}", "2'h2", f".O(), .I0({target})")
            cells.append({"cell": f"path_{i}_{k}", "pin": f"path_{i}_{k}/I0", "input": a, "bel": bel, "place": at, "carry": carry, "loads": loads})
        lut("LUT1", f"tap_{i}", take(record_start := tuple(cells[0]["place"]), 3), "D", "I0:A6", "2'h1", f".O(tap[{i}]), .I0(net[{16 * i}])")
        record.append(cells)
    (args.folder / "instrument.v").write_text(instrument_source(RINGS, f'    (* DONT_TOUCH = "TRUE" *) wire [{16 * RINGS - 1}:0] net;\n    (* DONT_TOUCH = "TRUE" *) wire [N-1:0] tap;', body))
    (args.folder / "instrument.xdc").write_text(constraints("net[*]"))
    (args.folder / "paths.json").write_text(json.dumps(record) + "\n")


if __name__ == "__main__":
    main()
