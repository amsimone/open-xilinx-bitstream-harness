#!/usr/bin/env python3
"""Generate an I/O logic probe whose data and control inputs take INT choices without evidence.

The chains are those of generate-iologic-probe.py: at every N-th pad site (bonded or not) an IDELAYE2 on DATAIN
into an ISERDESE2, or an OSERDESE2 returning through OFB into an ISERDESE2. Their fabric inputs are driven by
flip-flops in the CLB columns beside each edge. For every input pin, as listed by vivado/DumpHardBlockInputs.java,
the generator picks the switch path of up to three switches from a flip-flop output to the pin's IMUX wire that
sets the most Project X-Ray positions without evidence in the ledger, and locks it with nextpnr --fixed-routes.
Each flip-flop's LUT folds in the previous flip-flop and some I/O logic outputs, so every cell stays observable.

Build with OPENXC7=runs/nextpnr-io-encoding/toolchain, whose nextpnr-xilinx-fixedroutes has both the nodal-wire
and the I/O patches.
"""

import argparse
import collections
import gzip
import importlib.util
from pathlib import Path
from random import Random

HERE = Path(__file__).resolve().parent


def module(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), HERE / f"{name}.py")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


directed = module("generate-directed-routing-probe")
iologic = module("generate-iologic-probe")

# Site pins the probe drives, by chain. Clock pins and the tristate path are left out.
DELAY_PINS = ["CE", "INC", "LD", "LDPIPEEN", "REGRST"] + [f"CNTVALUEIN{i}" for i in range(5)] + ["DATAIN"]
ISERDES_PINS = ["CE1", "CE2", "BITSLIP", "DYNCLKSEL", "DYNCLKDIVSEL"]
OSERDES_PINS = [f"D{i}" for i in range(1, 9)] + ["OCE"]


def load_pins(path):
    """site -> pin -> (INT tile, IMUX wire, pips from the IMUX wire to the pin)."""
    pins = collections.defaultdict(dict)
    with gzip.open(path, "rt") as handle:
        for line in handle:
            field = line.rstrip("\n").split("\t")
            if len(field) != 7:
                continue
            site, _, pin, _, int_tile, imux, chain = field
            pins[site][pin] = (int_tile, imux, [pip for pip in chain.split(",") if pip])
    return pins


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("ledger", type=Path, help="device-positions.tsv.gz from the latest inventory")
    parser.add_argument("nodes", type=Path, help="INT node table from vivado/DumpIntNodes.java (gzip)")
    parser.add_argument("inputs", type=Path,
                        help="DumpHardBlockInputs.java output for ILOGICE3, OLOGICE3 and IDELAYE2")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--share", default="0/3", metavar="I/N", help="as in generate-iologic-probe.py")
    parser.add_argument("--serial", type=float, default=0.4, help="share of sites that take the serial chain")
    parser.add_argument("--columns", type=int, default=6,
                        help="INT columns from each edge whose CLB slices take source flip-flops")
    parser.add_argument("--covered-build", type=Path, action="append", default=[],
                        help="open build directory of an accepted replay not yet in the ledger (repeatable)")
    parser.add_argument("--part", default="xc7a35tcpg236-1")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    rng = Random(args.seed)
    first, step = map(int, args.share.split("/"))

    database = directed.Database(str(directed.xc7target.database(args.openxc7)), directed.PART)
    uncovered = directed.load_uncovered(args.ledger)
    for run in args.covered_build:
        directed.subtract_build(uncovered, run)
    fabric = directed.Fabric(database, uncovered, directed.load_nodes(args.nodes))
    layout = directed.clb_layout(Path(database.db_root))
    pins = load_pins(args.inputs)
    edge_x = max(int(directed.TILE.match(t).group(2)) for t in fabric.base if directed.TILE.match(t))

    # Source cells: a LUT6 and FDRE pair at every letter of the CLB slices beside the edges.
    cells = []
    for tile in sorted(fabric.grid.tiles()):
        match = directed.TILE.match(tile)
        if not match or not match.group(1).startswith("CLB"):
            continue
        x, y = int(match.group(2)), int(match.group(3))
        if args.columns <= x <= edge_x - args.columns:
            continue
        info = fabric.grid.gridinfo_at_tilename(tile)
        side = "L" if match.group(1).endswith("_L") else "R"
        int_tile = f"INT_{side}_X{x}Y{y}"
        if int_tile not in fabric.base:
            continue
        for coord, site in enumerate(sorted(info.sites, key=lambda s: int(s.split("X", 1)[1].split("Y", 1)[0]))):
            for letter in "ABCD":
                cells.append((tile, info.tile_type, int_tile, coord, site, letter))
    count = len(cells)
    prefix = {"INT_L": "LOGIC_OUTS_L", "INT_R": "LOGIC_OUTS"}
    source_at = {}
    for number, (tile, tile_type, int_tile, coord, site, letter) in enumerate(cells):
        site_pins, _, outs = layout[tile_type]
        index = outs[site_pins[coord][letter + "Q"]]
        source_at[int_tile, prefix[int_tile[:5]] + str(index)] = (number, tile, site_pins[coord][letter + "Q"],
                                                                  f"{tile_type[:5]}_LOGIC_OUTS{index}")

    # Chains: each chosen site takes one, and its fabric input pins become directed sinks.
    chosen = iologic.sites(args.part)[first::step]
    chains = []
    sinks = []
    for n, site in enumerate(chosen):
        serial = rng.random() < args.serial
        wanted = ([(f"OLOGIC_{site}", p) for p in OSERDES_PINS] if serial
                  else [(f"IDELAY_{site}", p) for p in DELAY_PINS]) + [(f"ILOGIC_{site}", p) for p in ISERDES_PINS]
        kind = None if serial else rng.choice(("VARIABLE", "VAR_LOAD"))
        chains.append((site, serial, kind))
        for pin_site, pin in wanted:
            if pin in pins.get(pin_site, {}):
                sinks.append((n, pin_site, pin))
    rng.shuffle(sinks)

    owner, driver, claimed = {}, {}, set()
    routes = collections.defaultdict(list)
    driven = {}           # (pin site, pin) -> net
    new_total = 0

    def free(node, net):
        return owner.get(node, net) == net

    for n, pin_site, pin in sinks:
        int_tile, sink, chain = pins[pin_site][pin]
        if int_tile not in fabric.base:
            continue
        kind = int_tile[:5]
        sink_node = fabric.node(int_tile, sink)
        used = {net for (s, _), net in driven.items() if s == pin_site}
        best = None
        for src in fabric.pips[kind].get(sink, ()):
            if (sink, src) not in fabric.bits[kind] or not fabric.allowed(int_tile, sink, src):
                continue
            gain_last = fabric.new_positions(int_tile, sink, src, claimed)
            options = []
            for up in fabric.drivers(int_tile, src):
                if (up[0], up[2]) in source_at:
                    options.append([up, (int_tile, sink, src)])
                    continue
                if up[2] in directed.RESERVED:
                    continue
                for top in fabric.drivers(up[0], up[2]):
                    if (top[0], top[2]) in source_at:
                        options.append([top, up, (int_tile, sink, src)])
            for path in options:
                net = source_at[path[0][0], path[0][2]][0]
                if net in used:
                    continue
                nodes = [fabric.node(t, d) for t, d, _ in path]
                if not all(free(node, net) for node in nodes) or not free(sink_node, net):
                    continue
                if not all(driver.get(node, hop) == hop for node, hop in zip(nodes, path)):
                    continue
                gain = set(gain_last)
                for t, d, s in path[:-1]:
                    gain.update(fabric.new_positions(t, d, s, claimed))
                score = len(gain) + rng.random() * 0.5
                if best is None or score > best[0]:
                    best = (score, net, path, nodes, gain)
        if best is None:
            continue
        _, net, path, nodes, gain = best
        for node, hop in zip(nodes, path):
            owner[node] = net
            driver[node] = hop
        claimed.update(gain)
        new_total += len(gain)
        driven[pin_site, pin] = net
        origin = source_at[path[0][0], path[0][2]]
        cell = cells[net]
        routes[net].append(f"SITEWIRE/{cell[4]}/{cell[5]}Q->{origin[1]}/{origin[2]}")
        routes[net].append(f"{origin[1]}/{origin[2]}->{origin[1]}/{origin[3]}")
        for t, d, s in path:
            routes[net].append(f"{t}/{s}->{t}/{d}")
        routes[net].extend(chain)
        pin_wire = chain[-1].split("->")[1] if chain else f"{int_tile}/{sink}"
        routes[net].append(f"{pin_wire}->SITEWIRE/{pin_site}/{pin}")

    def net(pin_site, pin):
        if (pin_site, pin) in driven:
            return f"state[{driven[pin_site, pin]}]"
        return f"state[{rng.randrange(count)}]"

    v = ["// Generated by openxc7/generate-iologic-directed-probe.py --seed %d" % args.seed,
         "module dense_routing_probe(input wire clk, switch0, switch1, output wire [3:0] led);",
         f"    wire [{count - 1}:0] state, lut;",
         "    wire rdy;",
         "    (* keep *) IDELAYCTRL ctrl (.REFCLK(clk), .RST(1'b0), .RDY(rdy));"]
    taps = []
    for n, (site, serial, kind) in enumerate(chains):
        width = rng.randint(2, 8)
        inits = ", ".join(f".INIT_Q{i}(1'b{rng.randint(0, 1)}), .SRVAL_Q{i}(1'b{rng.randint(0, 1)})" for i in range(1, 5))
        qs = [f"q{n}_{i}" for i in range(1, width + 1)]
        v.append(f"    wire {', '.join(qs)};")
        o, d, i = f"OLOGIC_{site}", f"IDELAY_{site}", f"ILOGIC_{site}"
        if serial:
            rate = rng.choice(("SDR", "DDR"))
            owidth = rng.randint(2, 8) if rate == "SDR" else rng.choice((4, 6, 8))
            data = ", ".join(f".D{k}({net(o, f'D{k}')})" for k in range(1, 9))
            v.append(f"    wire ofb{n};")
            v.append(f'    (* BEL = "{o}/OSERDESE2", keep *) OSERDESE2 #(.DATA_RATE_OQ("{rate}"), '
                     f'.DATA_RATE_TQ("BUF"), .DATA_WIDTH({owidth}), .TRISTATE_WIDTH(1), .SERDES_MODE("MASTER"), '
                     f".INIT_OQ(1'b{rng.randint(0, 1)}), .SRVAL_OQ(1'b{rng.randint(0, 1)})) o{n} "
                     f"(.CLK(clk), .CLKDIV(clk), {data}, .OCE({net(o, 'OCE')}), .RST(state[{rng.randrange(count)}]), "
                     f".OFB(ofb{n}));")
            source, iobdelay, extra, bel = f".OFB(ofb{n})", "NONE", ', .OFB_USED("TRUE")', ""
        else:
            cv = f"cv{n}"
            controls = (f".C(clk), .CE({net(d, 'CE')}), .INC({net(d, 'INC')}), .LD({net(d, 'LD')}), "
                        f".LDPIPEEN({net(d, 'LDPIPEEN')}), .REGRST({net(d, 'REGRST')}), ")
            if kind == "VAR_LOAD":
                controls += ".CNTVALUEIN({" + ", ".join(net(d, f"CNTVALUEIN{k}") for k in reversed(range(5))) + "}), "
            taps.append(f"^{cv}")
            v.append(f"    wire d{n}; wire [4:0] {cv};")
            v.append(f'    (* BEL = "{d}/IDELAYE2", keep *) IDELAYE2 #(.IDELAY_TYPE("{kind}"), '
                     f'.DELAY_SRC("DATAIN"), .IDELAY_VALUE({rng.randint(0, 31)}), .REFCLK_FREQUENCY(200.0), '
                     f'.HIGH_PERFORMANCE_MODE("{rng.choice(("TRUE", "FALSE"))}"), .SIGNAL_PATTERN("DATA")) '
                     f"i{n} ({controls}.DATAIN({net(d, 'DATAIN')}), .DATAOUT(d{n}), .CNTVALUEOUT({cv}));")
            source, iobdelay, extra, bel = f".DDLY(d{n})", "IFD", "", f'(* BEL = "{i}/ISERDESE2", keep *) '
        v.append(f'    {bel}ISERDESE2 #(.INTERFACE_TYPE("NETWORKING"), '
                 f'.DATA_RATE("SDR"), .DATA_WIDTH({width}), .IOBDELAY("{iobdelay}"), .NUM_CE(2), '
                 f'.SERDES_MODE("MASTER"){extra}, {inits}) s{n} (.CLK(clk), .CLKB(clk), .CLKDIV(clk), {source}, '
                 f".RST(state[{rng.randrange(count)}]), "
                 + ", ".join(f".{p}({net(i, p)})" for p in ISERDES_PINS) + ", "
                 + ", ".join(f".Q{k}({q})" for k, q in enumerate(qs, 1)) + ");")
        taps += qs
    # Each LUT folds the previous flip-flop and up to three I/O logic outputs into its own flip-flop.
    rng.shuffle(taps)
    spill = []
    for number, (tile, tile_type, int_tile, coord, site, letter) in enumerate(cells):
        group = taps[number::count]
        spill += group[3:]
        ins = [f"state[{(number - 1) % count}]"] + group[:3]
        if number < 2:
            ins.append(f"switch{number}")
        ins += ["1'b0"] * (6 - len(ins))
        ports = ", ".join(f".I{k}({s})" for k, s in enumerate(ins[:6]))
        v.append(f'    (* BEL = "{site}/{letter}6LUT" *) LUT6 #(.INIT(64\'h{rng.getrandbits(64):016x})) '
                 f"l{number} ({ports}, .O(lut[{number}]));")
        v.append(f'    (* BEL = "{site}/{letter}FF" *) FDRE #(.INIT(1\'b{rng.getrandbits(1)})) f{number} '
                 f"(.C(clk), .CE(1'b1), .R(1'b0), .D(lut[{number}]), .Q(state[{number}]));")
    for output in range(4):
        parts = [f"state[{k}]" for k in range(output, count, max(1, count // 6))][:6] + spill[output::4]
        if output == 3:
            parts.append("rdy")
        v.append(f"    assign led[{output}] = " + " ^ ".join(parts) + ";")
    v += ["endmodule", ""]
    fixed = []
    for number in sorted(routes):
        for pip in dict.fromkeys(routes[number]):
            fixed.append(f"state[{number}] {pip}")
    args.output.mkdir()
    (args.output / "probe.v").write_text("\n".join(v))
    (args.output / "fixed-routes.txt").write_text("\n".join(fixed) + "\n")
    print(f"{len(chosen)} sites, {count} source flip-flops, {len(driven)} of {len(sinks)} I/O logic inputs "
          f"directed through choices that would set {new_total} positions without evidence")


if __name__ == "__main__":
    main()
