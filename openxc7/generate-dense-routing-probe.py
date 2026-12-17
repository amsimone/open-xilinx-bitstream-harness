#!/usr/bin/env python3
"""Generate a placed Basys 3 routing probe that fills many slices.

Every chosen slice receives LUT6 and FDRE cells on the A to D positions. LUT inputs come from
flip-flops at a mix of nearby, diagonal and distant offsets. Some flip-flops take their data
input from a LUT in another slice, so the route enters through the slice bypass pin. A ring
through every flip-flop keeps the whole netlist observable from the LEDs.
"""

import argparse
from pathlib import Path
from random import Random

from prjxray.db import Database

from prjxray_corrections import PART
import xc7target


def slices(grid):
    result = []
    for tile in grid.tiles():
        info = grid.gridinfo_at_tilename(tile)
        if not info.tile_type.startswith("CLBL"):
            continue
        for site in info.sites:
            x, y = map(int, site.split("X", 1)[1].split("Y", 1))
            result.append((x, y, site))
    return sorted(result)


def offset(rng, profile, shape="vertical"):
    kind = rng.random()
    if kind < profile[0]:
        span = 2
    elif kind < profile[0] + profile[1]:
        span = 8
    else:
        span = 30
    while True:
        if shape == "vertical":
            dx, dy = rng.randint(-span // 2, span // 2), rng.randint(-span, span)
        elif shape == "horizontal":
            dx, dy = rng.randint(-span, span), rng.randint(-span // 4, span // 4)
        else:
            reach = rng.randint(1, span)
            dx, dy = rng.choice((-1, 1)) * reach, rng.choice((-1, 1)) * max(1, reach // 2)
        if (dx, dy) != (0, 0):
            return dx, dy


def generate(grid, seed, fraction, letters, profile, bypass, shape="vertical"):
    rng = Random(seed)
    every = slices(grid)
    chosen = sorted(rng.sample(every, round(len(every) * fraction)))
    cells = [(x, y, site, letter) for x, y, site in chosen for letter in letters]
    count = len(cells)
    by_site = {}
    for number, (x, y, site, letter) in enumerate(cells):
        by_site.setdefault((x, y), []).append(number)

    def source_near(number):
        x, y, _, _ = cells[number]
        for _ in range(20):
            dx, dy = offset(rng, profile, shape)
            if (x + dx, y + dy) in by_site:
                return rng.choice(by_site[x + dx, y + dy])
        return rng.choice(by_site[x, y])

    lines = ["module dense_routing_probe(input wire clk, switch0, switch1, output wire [3:0] led);",
             f"    wire [{count - 1}:0] state, lut;"]
    lut_target = list(range(count))
    if bypass:
        # A permutation that keeps most LUT outputs local and sends the rest to another slice.
        remote = [number for number in range(count) if rng.random() < bypass]
        shuffled = remote[:]
        rng.shuffle(shuffled)
        for source, target in zip(remote, shuffled):
            lut_target[target] = source
    for number, (x, y, site, letter) in enumerate(cells):
        inputs = [f"state[{(number - 1) % count}]"]
        while len(inputs) < 6:
            net = f"state[{source_near(number)}]"
            if net not in inputs:
                inputs.append(net)
        if number == 0:
            inputs[1] = "switch0"
        elif number == 1:
            inputs[1] = "switch1"
        rng.shuffle(inputs)
        ports = ", ".join(f".I{pin}({net})" for pin, net in enumerate(inputs))
        lines.append(f'    (* BEL = "{site}/{letter}6LUT" *) LUT6 #(.INIT(64\'h{rng.getrandbits(64):016x}))'
                     f" l{number} ({ports}, .O(lut[{number}]));")
    for (x, y), numbers in by_site.items():
        enable, reset = (f"state[{source_near(numbers[0])}]" for _ in range(2))
        for number in numbers:
            site, letter = cells[number][2], cells[number][3]
            lines.append(f'    (* BEL = "{site}/{letter}FF" *) FDRE #(.INIT(1\'b{rng.getrandbits(1)})) f{number} '
                         f"(.C(clk), .CE({enable}), .R({reset}), .D(lut[{lut_target[number]}]), .Q(state[{number}]));")
    for output in range(4):
        taps = [f"state[{number}]" for number in range(output, count, max(1, count // 6))][:6]
        lines.append(f"    assign led[{output}] = " + " ^ ".join(taps) + ";")
    lines += ["endmodule", ""]
    return cells, "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--fraction", type=float, default=1.0, help="share of CLB slices to fill")
    parser.add_argument("--luts", type=int, choices=range(1, 5), default=4, help="LUT and flip-flop pairs per slice")
    parser.add_argument("--letters", help="explicit LUT positions per slice, such as CD; overrides --luts")
    parser.add_argument("--profile", type=float, nargs=2, default=(0.5, 0.35), metavar=("NEAR", "MEDIUM"),
                        help="probabilities of a one-tile and an eight-row source offset; the rest reach 30 rows")
    parser.add_argument("--bypass", type=float, default=0.3,
                        help="share of flip-flops whose data input comes from a LUT in another slice")
    parser.add_argument("--shape", choices=("vertical", "horizontal", "diagonal"), default="vertical",
                        help="favour row offsets, column offsets, or two-to-one diagonal offsets for LUT sources")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    grid = Database(str(xc7target.database(args.openxc7)), PART).grid()
    letters = args.letters or "ABCD"[:args.luts]
    if not letters or set(letters) - set("ABCD") or len(set(letters)) != len(letters):
        parser.error("--letters takes distinct positions from ABCD")
    cells, source = generate(grid, args.seed, args.fraction, letters, args.profile, args.bypass, args.shape)
    args.output.mkdir()
    (args.output / "probe.v").write_text(source)
    (args.output / "placements.tsv").write_text(
        "site\tbel\n" + "".join(f"{site}\t{letter}6LUT\n" for _, _, site, letter in cells))
    print(f"Prepared {len(cells)} placed LUT and flip-flop pairs in {len({c[2] for c in cells})} slices")


if __name__ == "__main__":
    main()
