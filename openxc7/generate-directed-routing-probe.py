#!/usr/bin/env python3
"""Generate a placed Basys 3 routing probe whose LUT inputs use INT choices without evidence.

Every slice receives LUT6 and FDRE cells at the chosen letters, as in
generate-dense-routing-probe.py. For each LUT input this generator searches the switch choices
that can feed the input's IMUX wire. It prefers the choice whose Project X-Ray bits are set and
have no corroborating or controlled evidence in the given device-position ledger. The path back
to a flip-flop output may take up to two more switches: a doubles, singles or diagonal launch in
the source tile, or a local bounce. The chosen switches are written as a nextpnr --fixed-routes
file, so router2 keeps them and routes only the remaining nets. One input of every LUT is left to
the router and chains all flip-flops into a ring, which keeps every cell observable.
"""

import argparse
import collections
import gzip
import json
import re
from pathlib import Path
from random import Random

from prjxray.db import Database
from prjxray.grid_types import BlockType

from prjxray_corrections import PART

# FAN_ALT6 and FAN_ALT7 are the only way to the slice clock enables, so never borrow them as hops.
RESERVED = {"FAN_ALT6", "FAN_ALT7"}
TILE = re.compile(r"^(INT_[LR]|CLBL[LM]_[LR])_X(\d+)Y(\d+)$")


def load_uncovered(path):
    """Return {(frame, word): mask} of X-Ray candidate positions without evidence."""
    result = {}
    with gzip.open(path, "rt") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        column = {name: index for index, name in enumerate(header)}
        for line in handle:
            field = line.rstrip("\n").split("\t")
            frame = int(field[column["frame"]], 16)
            if (frame >> 23) & 7:
                continue
            value = {name: int(field[column[name]], 16) for name in
                     ("frame_ecc", "xray_candidate", "vivado_corroborated", "controlled")}
            mask = value["xray_candidate"] & ~(value["vivado_corroborated"] | value["controlled"]) & ~value["frame_ecc"]
            if mask:
                result[frame, int(field[column["word"]])] = mask
    return result


def subtract_build(uncovered, run):
    """Clear positions that an accepted but not yet inventoried replay already sets."""
    import csv
    with (run / "feature-ledger.tsv").open() as source:
        for row in csv.DictReader(source, delimiter="\t"):
            for field in filter(None, row["frame_bits"].split(";")):
                frame, word, bit = field.split("=")[0].split("_")
                key = (int(frame, 16), int(word))
                if key in uncovered:
                    uncovered[key] &= ~(1 << int(bit))


def load_nodes(path):
    """Map (tile, wire) to a node name and the node to its INT members."""
    node_of, members = {}, collections.defaultdict(list)
    with gzip.open(path, "rt") as handle:
        for line in handle:
            tile, wire, node, _ = line.rstrip("\n").split("\t")
            node_of[tile, wire] = node
            members[node].append((tile, wire))
    return node_of, members


class Fabric:
    def __init__(self, database, uncovered, nodes):
        self.db = database
        self.grid = database.grid()
        self.uncovered = uncovered
        self.node_of, self.members = nodes
        self.pips = {}        # tile type -> dst -> [src]
        self.bits = {}        # tile type -> (dst, src) -> [(minor, bit)] that the choice sets
        self.base = {}        # INT tile -> (frame base, word offset)
        for tile in self.grid.tiles():
            info = self.grid.gridinfo_at_tilename(tile)
            if info.tile_type in ("INT_L", "INT_R"):
                block = info.bits[BlockType.CLB_IO_CLK]
                self.base[tile] = (block.base_address, block.offset)
        root = Path(database.db_root)
        for tile_type in ("INT_L", "INT_R"):
            data = json.loads((root / f"tile_type_{tile_type}.json").read_text())
            uphill = collections.defaultdict(list)
            for pip in data["pips"].values():
                uphill[pip["dst_wire"]].append(pip["src_wire"])
            self.pips[tile_type] = uphill
            segbits = database.get_tile_segbits(tile_type).segbits[BlockType.CLB_IO_CLK]
            table = {}
            for name, bits in segbits.items():
                _, dst, src = name.split(".", 2)
                table[dst, src] = [(bit.word_column, bit.word_bit) for bit in bits if bit.isset]
            self.bits[tile_type] = table

    def node(self, tile, wire):
        return self.node_of.get((tile, wire), f"{tile}/{wire}")

    def new_positions(self, tile, dst, src, claimed):
        """Uncovered positions a choice would set, excluding positions claimed by earlier choices."""
        frame, offset = self.base[tile]
        found = []
        for minor, bit in self.bits[tile[:5]].get((dst, src), ()):
            key = (frame + minor, offset + bit // 32)
            if self.uncovered.get(key, 0) >> (bit % 32) & 1 and (key, bit % 32) not in claimed:
                found.append((key, bit % 32))
        return found

    def drivers(self, tile, wire):
        """Switches (tile, dst, src) that drive the node containing tile/wire."""
        node = self.node(tile, wire)
        result = []
        for member_tile, member_wire in self.members.get(node, [(tile, wire)]):
            if member_tile in self.base:
                for src in self.pips[member_tile[:5]].get(member_wire, ()):
                    result.append((member_tile, member_wire, src))
        return result


def clb_layout(root):
    """Per CLB tile type: site x_coord -> pin -> wire, pin wire -> IMUX index, output wire -> LOGIC_OUTS index."""
    layout = {}
    for tile_type in ("CLBLL_L", "CLBLL_R", "CLBLM_L", "CLBLM_R"):
        data = json.loads((root / f"tile_type_{tile_type}.json").read_text())
        pins = {site["x_coord"]: {pin: value["wire"] for pin, value in site["site_pins"].items()}
                for site in data["sites"]}
        imux, outs = {}, {}
        for pip in data["pips"].values():
            source, sink = pip["src_wire"], pip["dst_wire"]
            if "_IMUX" in source:
                imux[sink] = int(source.rsplit("IMUX", 1)[1])
            if "_LOGIC_OUTS" in sink:
                outs[source] = int(sink.rsplit("LOGIC_OUTS", 1)[1])
        layout[tile_type] = (pins, imux, outs)
    return layout


def generate(fabric, layout, seed, letters, ring_pin, depth2, fraction=1.0, pass_through=False, passed=None):
    rng = Random(seed)
    passed = passed if passed is not None else [0]
    # Slices in CLB tiles with an INT tile at the same coordinates.
    cells, clb_of = [], {}
    for tile in sorted(fabric.grid.tiles()):
        match = TILE.match(tile)
        if not match or not match.group(1).startswith("CLB"):
            continue
        info = fabric.grid.gridinfo_at_tilename(tile)
        side = "L" if match.group(1).startswith("CLBLL_L") or match.group(1).startswith("CLBLM_L") else "R"
        int_tile = f"INT_{side}_X{match.group(2)}Y{match.group(3)}"
        if int_tile not in fabric.base:
            continue
        sites = sorted(info.sites, key=lambda name: int(name.split("X", 1)[1].split("Y", 1)[0]))
        for coord, site in enumerate(sites):
            if fraction < 1 and rng.random() >= fraction:
                continue  # leave room for the LED logic
            for letter in letters:
                clb_of[len(cells)] = tile
                cells.append((tile, info.tile_type, int_tile, coord, site, letter))
    count = len(cells)
    prefix = {"INT_L": ("IMUX_L", "LOGIC_OUTS_L"), "INT_R": ("IMUX", "LOGIC_OUTS")}

    # Flip-flop outputs reachable through each INT tile's LOGIC_OUTS wires.
    source_at = {}
    for number, (tile, tile_type, int_tile, coord, site, letter) in enumerate(cells):
        pins, imux, outs = layout[tile_type]
        index = outs[pins[coord][letter + "Q"]]
        source_at[int_tile, prefix[int_tile[:5]][1] + str(index)] = (number, tile, pins[coord][letter + "Q"],
                                                                      f"{tile_type[:5]}_LOGIC_OUTS{index}")

    owner = {}            # node -> net number
    claimed = set()
    routes = collections.defaultdict(list)
    inputs = [[None] * 6 for _ in range(count)]
    directed = 0
    new_total = 0

    def free(node, net):
        return owner.get(node, net) == net

    def commit(number, pin, net, path, nodes, gain):
        nonlocal directed, new_total
        tile, tile_type, int_tile, coord, site, letter = cells[number]
        pins, imux, outs = layout[tile_type]
        pin_wire = pins[coord][f"{letter}{pin + 1}"]
        for node in nodes:
            owner[node] = net
        claimed.update(gain)
        new_total += len(gain)
        inputs[number][pin] = net
        directed += 1
        source = cells[net]
        origin = source_at[path[0][0], path[0][2]]
        # Site pips at both ends let router2 adopt the arc as complete instead of rerouting it.
        routes[net].append(f"SITEWIRE/{source[4]}/{source[5]}Q->{origin[1]}/{origin[2]}")
        routes[net].append(f"{origin[1]}/{origin[2]}->{origin[1]}/{origin[3]}")
        for t, d, s in path:
            routes[net].append(f"{t}/{s}->{t}/{d}")
        routes[net].append(f"{tile}/{tile_type[:5]}_IMUX{imux[pin_wire]}->{tile}/{pin_wire}")
        routes[net].append(f"{tile}/{pin_wire}->SITEWIRE/{site}/{letter}{pin + 1}")

    if pass_through:
        # LUT inputs by the INT IMUX wire that feeds them.
        sink_at = {}
        for number, (tile, tile_type, int_tile, coord, site, letter) in enumerate(cells):
            pins, imux, outs = layout[tile_type]
            for pin in range(6):
                if pin != ring_pin:
                    sink_at[int_tile, prefix[int_tile[:5]][0] + str(imux[pins[coord][f"{letter}{pin + 1}"]])] = (number, pin)
        imux_downhill = {}
        for kind in ("INT_L", "INT_R"):
            table = collections.defaultdict(list)
            for dst, sources in fabric.pips[kind].items():
                if dst.startswith(prefix[kind][0]) and dst[len(prefix[kind][0]):].isdigit():
                    for src in sources:
                        if (dst, src) in fabric.bits[kind]:
                            table[src].append(dst)
            imux_downhill[kind] = table
        clb_int = {cell[2] for cell in cells}
        others = sorted(tile for tile in fabric.base if tile not in clb_int)
        rng.shuffle(others)
        for middle in others:
            kind = middle[:5]
            for dst, sources in fabric.pips[kind].items():
                # Ends of the wire this switch launches, in INT tiles that have LUT inputs.
                ends = [(t, w) for t, w in fabric.members.get(fabric.node(middle, dst), ())
                        if t != middle and t in clb_int]
                if not ends:
                    continue
                best = None
                for src in sources:
                    gain_middle = fabric.new_positions(middle, dst, src, claimed)
                    if not gain_middle:
                        continue
                    ups = [(t, d, s) for t, d, s in fabric.drivers(middle, src) if (t, s) in source_at]
                    if not ups:
                        continue
                    for end_tile, end_wire in ends:
                        for sink in imux_downhill[end_tile[:5]].get(end_wire, ()):
                            target = sink_at.get((end_tile, sink))
                            if target is None or inputs[target[0]][target[1]] is not None:
                                continue
                            for up in ups:
                                net = source_at[up[0], up[2]][0]
                                if net in inputs[target[0]]:
                                    continue
                                path = [up, (middle, dst, src), (end_tile, sink, end_wire)]
                                nodes = [fabric.node(t, d) for t, d, _ in path]
                                if not all(free(node, net) for node in nodes):
                                    continue
                                gain = set(gain_middle)
                                for t, d, s in (path[0], path[2]):
                                    gain.update(fabric.new_positions(t, d, s, claimed))
                                score = len(gain_middle) * 4 + len(gain) + rng.random() * 0.5
                                if best is None or score > best[0]:
                                    best = (score, target, net, path, nodes, gain)
                if best is not None:
                    _, (number, pin), net, path, nodes, gain = best
                    commit(number, pin, net, path, nodes, gain)
                    passed[0] += 1

    order = list(range(count))
    rng.shuffle(order)
    for number in order:
        tile, tile_type, int_tile, coord, site, letter = cells[number]
        pins, imux, outs = layout[tile_type]
        kind = int_tile[:5]
        for pin in range(6):
            if pin == ring_pin or inputs[number][pin] is not None:
                continue
            pin_wire = pins[coord][f"{letter}{pin + 1}"]
            sink = prefix[kind][0] + str(imux[pin_wire])
            sink_node = fabric.node(int_tile, sink)
            best = None
            for src in fabric.pips[kind].get(sink, ()):
                if (sink, src) not in fabric.bits[kind]:
                    continue
                gain_last = fabric.new_positions(int_tile, sink, src, claimed)
                # Paths: [(tile, dst, src)] ending at a flip-flop LOGIC_OUTS wire.
                options = []
                if (int_tile, src) in source_at:
                    options.append([(int_tile, sink, src)])
                else:
                    for up_tile, up_dst, up_src in fabric.drivers(int_tile, src):
                        if (up_tile, up_src) in source_at:
                            options.append([(up_tile, up_dst, up_src), (int_tile, sink, src)])
                        elif depth2 and up_tile == int_tile and up_src.startswith(("FAN_ALT", "BYP_ALT")) and up_src not in RESERVED:
                            for top_tile, top_dst, top_src in fabric.drivers(up_tile, up_src):
                                if top_tile == up_tile and (top_tile, top_src) in source_at:
                                    options.append([(top_tile, top_dst, top_src), (up_tile, up_dst, up_src),
                                                    (int_tile, sink, src)])
                for path in options:
                    net = source_at[path[0][0], path[0][2]][0]
                    if net in inputs[number]:
                        continue
                    nodes = [fabric.node(t, d) for t, d, _ in path]
                    if not all(free(node, net) for node in nodes) or not free(sink_node, net):
                        continue
                    gain = set(gain_last)
                    for t, d, s in path[:-1]:
                        gain.update(fabric.new_positions(t, d, s, claimed))
                    score = len(gain) + rng.random() * 0.5
                    if gain and (best is None or score > best[0]):
                        best = (score, net, path, nodes, gain)
            if best is None:
                continue
            _, net, path, nodes, gain = best
            commit(number, pin, net, path, nodes, gain)

    lines = ["module dense_routing_probe(input wire clk, switch0, switch1, output wire [3:0] led);",
             f"    wire [{count - 1}:0] state, lut;"]
    for number, (tile, tile_type, int_tile, coord, site, letter) in enumerate(cells):
        nets = inputs[number]
        nets[ring_pin] = (number - 1) % count
        names = [f"state[{net}]" if net is not None else None for net in nets]
        spare = [n for n in range(6) if names[n] is None]
        for pin in spare:
            while True:
                candidate = f"state[{rng.randrange(count)}]"
                if candidate not in names:
                    names[pin] = candidate
                    break
        if number in (0, 1) and spare:
            names[spare[0]] = f"switch{number}"
        ports = ", ".join(f".I{pin}({net})" for pin, net in enumerate(names))
        lines.append(f'    (* BEL = "{site}/{letter}6LUT" *) LUT6 #(.INIT(64\'h{rng.getrandbits(64):016x}))'
                     f" l{number} ({ports}, .O(lut[{number}]));")
    by_slice = collections.defaultdict(list)
    for number, cell in enumerate(cells):
        by_slice[cell[4]].append(number)
    for site, numbers in by_slice.items():
        # Constant enable and reset keep the routed control nets away from the locked wires.
        enable, reset = "1'b1", "1'b0"
        for number in numbers:
            letter = cells[number][5]
            lines.append(f'    (* BEL = "{site}/{letter}FF" *) FDRE #(.INIT(1\'b{rng.getrandbits(1)})) f{number} '
                         f"(.C(clk), .CE({enable}), .R({reset}), .D(lut[{number}]), .Q(state[{number}]));")
    for output in range(4):
        taps = [f"state[{number}]" for number in range(output, count, max(1, count // 6))][:6]
        lines.append(f"    assign led[{output}] = " + " ^ ".join(taps) + ";")
    lines += ["endmodule", ""]
    fixed = []
    for net in sorted(routes):
        for pip in dict.fromkeys(routes[net]):
            fixed.append(f"state[{net}] {pip}")
    return cells, "\n".join(lines), "\n".join(fixed) + "\n", directed, new_total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("ledger", type=Path, help="device-positions.tsv.gz from the latest inventory")
    parser.add_argument("nodes", type=Path, help="INT node table from vivado/DumpIntNodes.java (gzip)")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--letters", default="AB", help="LUT positions per slice, such as CD")
    parser.add_argument("--ring-pin", type=int, choices=range(6), default=0,
                        help="LUT input left to the router for the flip-flop ring")
    parser.add_argument("--fraction", type=float, default=1.0,
                        help="share of slices to fill; four letters need a few free slices for the LED logic")
    parser.add_argument("--covered-build", type=Path, action="append", default=[],
                        help="open build directory of an accepted replay not yet in the ledger (repeatable)")
    parser.add_argument("--pass-through", action="store_true",
                        help="first route flip-flop outputs through switches in INT tiles without LUTs")
    parser.add_argument("--no-bounce", action="store_true", help="only direct and one-launch paths")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if set(args.letters) - set("ABCD") or len(set(args.letters)) != len(args.letters):
        parser.error("--letters takes distinct positions from ABCD")
    database = Database(str(args.openxc7 / "share/prjxray-db/artix7"), PART)
    uncovered = load_uncovered(args.ledger)
    for run in args.covered_build:
        subtract_build(uncovered, run)
    fabric = Fabric(database, uncovered, load_nodes(args.nodes))
    layout = clb_layout(Path(database.db_root))
    passed = [0]
    cells, source, fixed, directed, new_total = generate(fabric, layout, args.seed, args.letters, args.ring_pin,
                                                          not args.no_bounce, args.fraction,
                                                          args.pass_through, passed)
    args.output.mkdir()
    (args.output / "probe.v").write_text(source)
    (args.output / "fixed-routes.txt").write_text(fixed)
    (args.output / "placements.tsv").write_text(
        "site\tbel\n" + "".join(f"{cell[4]}\t{cell[5]}6LUT\n" for cell in cells))
    print(f"Prepared {len(cells)} LUT and flip-flop pairs; {directed} inputs directed through choices "
          f"that would set {new_total} positions without evidence ({passed[0]} pass through INT tiles without LUTs)")


if __name__ == "__main__":
    main()
