#!/usr/bin/env python3
"""Generate a Basys 3 probe that sets the slice storage features of every slice.

Each slice becomes one of two kinds, placed by BEL attributes:

  dual   at the chosen letters, a LUT6 into the flip-flop and a LUT5 on the same five inputs into the 5FF, so
         the 5FF data mux takes the LUT's O5 output (5FFMUX.IN_A); with --bypass, that share of 5FFs reads
         the bypass input instead (5FFMUX.IN_B)
  latch  at the chosen letters, a LUT6 into an LDCE gated by the clock (LATCH)

The 5LUT and 6LUT of a letter share their first five inputs in the same order: pinned separately with
different nets, router2 could not resolve their shared pins.
"""

import argparse
import json
import os
import re
from pathlib import Path
from random import Random

DB = Path(os.environ.get("PRJXRAY_DB", Path.home() / "openxc7/share/prjxray-db"))
DB = DB / "artix7" if (DB / "artix7").is_dir() else DB


def slices():
    grid = json.loads((DB / "xc7a50t/tilegrid.json").read_text())
    found = [site for tile in grid.values() if tile["type"].startswith("CLBL")
             for site in tile["sites"] if site.startswith("SLICE_")]
    return sorted(found, key=lambda s: tuple(map(int, re.findall(r"\d+", s))))


def coordinate(site):
    return tuple(map(int, re.findall(r"\d+", site)))


def arith(args, cells, count, v, taps):
    """CARRY4 slices among those the fill left free; their own random stream keeps the fill unchanged."""
    import bisect
    rng = Random(args.seed * 7919 + 1)
    filled = {site for site, _, _ in cells}
    # The first storage index of each filled site, in coordinate order, to find nearby nets.
    starts, index = [], 0
    for site, letter, kind in cells:
        starts.append((coordinate(site), index))
        index += 2 if kind == "dual" else 1
    keys = [key for key, _ in starts]
    chosen = [site for site in slices() if site not in filled and rng.random() < args.arith]
    placed = set(chosen)
    outputs = []
    for number, site in enumerate(chosen):
        x, y = coordinate(site)
        at = starts[min(len(starts) - 1, bisect.bisect_left(keys, (x, y)))][1]

        def near():
            return f"q[{min(count - 1, max(0, at + rng.randint(-args.spread, args.spread)))}]"
        below = f"SLICE_X{x}Y{y - 1}"
        # Chained CARRY4s pinned by BEL failed nextpnr's constraint check (cc100 at SLICE_X9Y5 in sf3).
        chained = below in placed and rng.random() < args.chain
        sums, o5_di = [], {}
        # A net on CYINIT enters through AX (PRECYINIT.AX; constants only set C0 and C1), so DI[A] cannot take the
        # bypass AX as well: it comes from A's 5LUT (cc10 at SLICE_X1Y1 failed the constraint check otherwise).
        cyinit_net = not chained and args.cyinit_net and rng.random() < args.cyinit_net
        for letter in "ABCD":
            # Six distinct inputs: Yosys shrinks a LUT with constant or repeated inputs, and the smaller LUT no
            # longer packs beside its pinned CARRY4 (constraint check failure of cc10 in sf4).
            sources = []
            while len(sources) < 6:
                candidate = near()
                if candidate not in sources:
                    sources.append(candidate)
            ports = ", ".join(f".I{k}({source})" for k, source in enumerate(sources))
            v.append(f"    wire c{number}{letter};")
            v.append(f'    (* BEL = "{site}/{letter}6LUT" *) LUT6 #(.INIT(64\'h{rng.getrandbits(64):016x})) '
                     f"cl{number}{letter} ({ports}, .O(c{number}{letter}));")
            sums.append(f"c{number}{letter}")
            if (cyinit_net and letter == "A") or rng.random() < args.o5_di:
                # DI from the letter's own O5 (CARRY4.xCY0); bypass DI left those bits unset in every slice.
                ports5 = ", ".join(f".I{k}({source})" for k, source in enumerate(sources[:5]))
                v.append(f"    wire d{number}{letter};")
                v.append(f'    (* BEL = "{site}/{letter}5LUT" *) LUT5 #(.INIT(32\'h{rng.getrandbits(32):08x})) '
                         f"cd{number}{letter} ({ports5}, .O(d{number}{letter}));")
                o5_di[letter] = f"d{number}{letter}"
        di = [o5_di.get(letter) or near() for letter in "ABCD"]
        carry_in = f".CI(co_{chosen.index(below)}[3]), .CYINIT(1'b0)" if chained else f".CI(1'b0), .CYINIT(1'b{rng.getrandbits(1)})"
        if cyinit_net:
            carry_in = f".CI(1'b0), .CYINIT({near()})"
        v.append(f"    wire [3:0] o_{number}, co_{number};")
        v.append(f'    (* BEL = "{site}/CARRY4" *) CARRY4 cc{number} ({carry_in}, '
                 f".DI({{{', '.join(reversed(di))}}}), .S({{{', '.join(reversed(sums))}}}), "
                 f".O(o_{number}), .CO(co_{number}));")
        # A letter's sum and carry leave the slice through the same output mux, so each letter exports one of
        # them (both left router2 thousands of overused wires). CO3 stays inside: used outside, nextpnr
        # relocates it through a CARRY4 above.
        outputs += [f"co_{number}[{k}]" if k < 3 and rng.random() < 0.5 else f"o_{number}[{k}]" for k in range(4)]
    for k, name in enumerate(outputs):
        taps[k % 4].append(name)
    print(f"{len(chosen)} CARRY4 slices")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--letters", type=int, default=2, help="letters per slice, chosen at random")
    parser.add_argument("--latch", type=float, default=0.3, help="share of slices in latch mode")
    parser.add_argument("--bypass", type=float, default=0.0, help="share of 5FFs that read the bypass input")
    parser.add_argument("--fraction", type=float, default=0.5, help="share of slices to fill")
    parser.add_argument("--spread", type=int, default=12,
                        help="LUT inputs come from storage cells at most this many places away in coordinate order")
    parser.add_argument("--arith", type=float, default=0.0,
                        help="share of the unfilled slices that take a CARRY4 whose DI inputs come through the "
                             "bypass pins (xCY0), with a constant or chained carry-in, and whose sums and carries "
                             "leave the slice (OUTMUX.XOR, OUTMUX.CY)")
    parser.add_argument("--cyinit-net", type=float, default=0.0,
                        help="share of unchained CARRY4s whose CYINIT is a nearby net (through AX)")
    parser.add_argument("--o5-di", type=float, default=0.0,
                        help="share of CARRY4 letters whose DI is their own 5LUT output instead of a bypass input")
    parser.add_argument("--chain", type=float, default=0.0,
                        help="share of CARRY4 slices above another that take its carry out (PRECYINIT.CIN)")
    args = parser.parse_args()
    rng = Random(args.seed)
    cells = []    # (site, letter, kind)
    for site in slices():
        if rng.random() >= args.fraction:
            continue
        kind = "latch" if rng.random() < args.latch else "dual"
        for letter in sorted(rng.sample("ABCD", args.letters)):
            cells.append((site, letter, kind))
    # Storage outputs: one per latch or flip-flop, two per dual letter.
    outputs = []
    for number, (site, letter, kind) in enumerate(cells):
        outputs.append(f"q[{len(outputs)}]")
        if kind == "dual":
            outputs.append(f"q[{len(outputs)}]")
    count = len(outputs)
    v = ["// Generated by openxc7/generate-slice-fill-probe.py --seed %d" % args.seed,
         "module dense_routing_probe(input wire clk, switch0, switch1, output wire [3:0] led);",
         f"    wire [{count - 1}:0] q;"]
    index = 0
    for number, (site, letter, kind) in enumerate(cells):
        def near():
            return f"q[{min(count - 1, max(0, index + rng.randint(-args.spread, args.spread)))}]"
        shared = [f"q[{(index - 1) % count}]"] + [near() for _ in range(4)]
        if number < 2:
            shared[1] = f"switch{number}"
        sixth = near()
        ports6 = ", ".join(f".I{k}({s})" for k, s in enumerate(shared + [sixth]))
        v.append(f"    wire o6_{number};")
        v.append(f'    (* BEL = "{site}/{letter}6LUT" *) LUT6 #(.INIT(64\'h{rng.getrandbits(64):016x})) '
                 f"l6_{number} ({ports6}, .O(o6_{number}));")
        if kind == "latch":
            v.append(f'    (* BEL = "{site}/{letter}FF" *) LDCE #(.INIT(1\'b{rng.getrandbits(1)})) '
                     f"s{number} (.G(clk), .GE(1'b1), .CLR(1'b0), .D(o6_{number}), .Q(q[{index}]));")
            index += 1
            continue
        v.append(f'    (* BEL = "{site}/{letter}FF" *) FDRE #(.INIT(1\'b{rng.getrandbits(1)})) '
                 f"f{number} (.C(clk), .CE(1'b1), .R(1'b0), .D(o6_{number}), .Q(q[{index}]));")
        index += 1
        if rng.random() < args.bypass:
            data = near()
        else:
            ports5 = ", ".join(f".I{k}({s})" for k, s in enumerate(shared))
            v.append(f"    wire o5_{number};")
            v.append(f'    (* BEL = "{site}/{letter}5LUT" *) LUT5 #(.INIT(32\'h{rng.getrandbits(32):08x})) '
                     f"l5_{number} ({ports5}, .O(o5_{number}));")
            data = f"o5_{number}"
        v.append(f'    (* BEL = "{site}/{letter}5FF" *) FDRE #(.INIT(1\'b{rng.getrandbits(1)})) '
                 f"g{number} (.C(clk), .CE(1'b1), .R(1'b0), .D({data}), .Q(q[{index}]));")
        index += 1
    taps = [[f"q[{k}]" for k in range(output, count, count // 6)] for output in range(4)]
    if args.arith:
        arith(args, cells, count, v, taps)
    for output in range(4):
        v.append(f"    assign led[{output}] = " + " ^ ".join(taps[output]) + ";")
    v += ["endmodule", ""]
    args.output.mkdir(parents=True)
    (args.output / "probe.v").write_text("\n".join(v))
    kinds = [kind for _, _, kind in cells]
    print(f"{len(cells)} letters: {kinds.count('dual')} dual, {kinds.count('latch')} latch; {count} storage cells")


if __name__ == "__main__":
    main()
