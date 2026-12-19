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
import xc7target

# FAN_ALT6 and FAN_ALT7 are the only way to the slice clock enables, so never borrow them as hops.
RESERVED = {"FAN_ALT6", "FAN_ALT7"}
WRAPPED = re.compile(r"_(N\d_3|S\d_0)$")
# Every wire entering from below wraps in the bottom row of a half region, and every wire entering from above in
# the top row: at INT_L_X10Y0, BYP_BOUNCE_N3_2, _3, _6 and _7 are FAN_BOUNCE6, 2, 4 and 0 of the same tile.
WRAPPED_BOTTOM = re.compile(r"_N\d_\d$")
WRAPPED_TOP = re.compile(r"_S\d_\d$")
SINGLE = re.compile(r"^[NSEW][LR]1(BEG|END)")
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
        self.regclk_ties = set()  # INT tiles whose FAN_BOUNCE5 carries the constant tie of a RAMB18 REGCLK pin
        for tile in self.grid.tiles():
            info = self.grid.gridinfo_at_tilename(tile)
            if info.tile_type in ("INT_L", "INT_R"):
                block = info.bits[BlockType.CLB_IO_CLK]
                self.base[tile] = (block.base_address, block.offset)
            elif info.tile_type in ("BRAM_L", "BRAM_R"):
                x, y = map(int, re.search(r"_X(\d+)Y(\d+)$", tile).groups())
                side = "INT_L" if info.tile_type == "BRAM_L" else "INT_R"
                self.regclk_ties.update(f"{side}_X{x}Y{y + dy}" for dy in (0, 4))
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

    def allowed(self, tile, dst, src):
        """False for choices whose Project X-Ray bits Vivado replays did not reproduce (seen in probe p3)."""
        x, y = map(int, re.search(r"_X(\d+)Y(\d+)$", tile).groups())
        # Wires entering from the row above wrap at the bottom of a region and beside the clock row;
        # Vivado sets those choices one frame over (as with BYP_ALT0.BYP_BOUNCE_N3_3 at the bottom row).
        # Rows at the bottom (y % 25 == 0) and top (24) of each half region: wires entering from beyond the row
        # (*_N<n>_3 below, *_S<n>_0 above) and single-length L1/R1 wires wrap there. Vivado set such choices one
        # frame over or not at all in probes p3, q1 and q4 (as with BYP_ALT0.BYP_BOUNCE_N3_3 at the bottom row).
        if y % 25 in (0, 24) and (WRAPPED.search(src) or SINGLE.match(src) or SINGLE.match(dst)):
            return False
        # In those rows a source wire can share its node with a wrapped wire of the same tile (FAN_BOUNCE2 and
        # BYP_BOUNCE_N3_3 at INT_L_X20Y0), and nextpnr then emits the parallel wrapped switch for the arc (h121).
        edge = WRAPPED_BOTTOM if y % 25 == 0 else WRAPPED_TOP if y % 25 == 24 else None
        if edge and any(t == tile and (WRAPPED.search(w) or edge.search(w))
                        for t, w in self.members.get(self.node_of.get((tile, src)), ())):
            return False
        # Launches toward the configuration column from INT_L_X36 set none of the predicted bits.
        if x == 36 and dst.startswith(("EE4BEG", "WL1BEG_N3")):
            return False
        return True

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
                    if self.allowed(member_tile, member_wire, src):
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


def load_hard_inputs(path):
    """Map DSP48E1 and RAMB18 sites -> (site type, [(pin, INT tile, IMUX wire, pips from the IMUX wire to the pin)])."""
    sites = {}
    with gzip.open(path, "rt") as handle:
        for line in handle:
            site, site_type, pin, _, int_tile, imux, chain = line.rstrip("\n").split("\t")
            if site_type != "DSP48E1" and bram_port(pin) is None:
                continue
            sites.setdefault(site, (site_type, []))[1].append(
                (pin, int_tile, imux, [pip for pip in chain.split(",") if pip]))
    return sites


# RAMB18E1 logical ports by physical site pin. The lower half of a BRAM tile is a FIFO18E1 site with its
# own names for three of them. ADDR*TIEHIGH have no port of their own.
BRAM_BUSES = {"ADDRARDADDR": 14, "ADDRBWRADDR": 14, "DIADI": 16, "DIBDI": 16, "DIPADIP": 2, "DIPBDIP": 2,
              "WEA": 2, "WEBWE": 4}
BRAM_SINGLE = {"ENARDEN": "ENARDEN", "RDEN": "ENARDEN", "ENBWREN": "ENBWREN", "WREN": "ENBWREN",
               "REGCEAREGCE": "REGCEAREGCE", "REGCE": "REGCEAREGCE", "REGCEB": "REGCEB"}


def bram_port(pin):
    """(port, bit or None) of the RAMB18E1 port that a physical site pin carries, or None."""
    if pin in BRAM_SINGLE:
        return BRAM_SINGLE[pin], None
    match = re.fullmatch(r"([A-Z]+?)(\d+)", pin)
    if not match or match.group(1) not in BRAM_BUSES:
        return None
    port, index = match.group(1), int(match.group(2))
    if port in ("WEA", "WEBWE"):
        return None  # nextpnr spreads each write enable over a pair of pins; leave them to the router
    return (port, index) if index < BRAM_BUSES[port] else None


def bram_instance(number, site, driven, write_enables=None):
    """A RAMB18E1 at site, 18 bits wide on both ports, whose physical pins take the given nets.

    write_enables gives nets for the WEA and WEBWE bits. Tied to 0, nextpnr sometimes drove them from a LUT when
    the INT constant ties were taken, and Vivado then found the LUT route on its own ground tie (hb63, hb64)."""
    logical = {bram_port(pin): net for pin, net in driven.items()}
    for index, net in enumerate(write_enables or ()):
        bus = "WEA" if index < BRAM_BUSES["WEA"] else "WEBWE"
        logical[bus, index if bus == "WEA" else index - BRAM_BUSES["WEA"]] = net
    ports = []
    for bus, width in BRAM_BUSES.items():
        bits = [logical.get((bus, index), "1'b0") for index in reversed(range(width))]
        ports.append(f".{bus}({{{', '.join(bits)}}})")
    zero = "1'b0"
    for port in dict.fromkeys(BRAM_SINGLE.values()):
        ports.append(f".{port}({logical.get((port, None), zero)})")
    return (f'    (* BEL = "{site}/RAMB18E1", keep *) RAMB18E1 #(.RAM_MODE("TDP"), .READ_WIDTH_A(18), '
            f'.WRITE_WIDTH_A(18), .READ_WIDTH_B(18), .WRITE_WIDTH_B(18), .DOA_REG(0), .DOB_REG(0)) b{number} '
            f"(.CLKARDCLK(clk), .CLKBWRCLK(clk), {', '.join(ports)}, .RSTRAMARSTRAM(1'b0), .RSTRAMB(1'b0), "
            f".RSTREGARSTREG(1'b0), .RSTREGB(1'b0), .DOADO(bram_do[{16 * number + 15}:{16 * number}]));")


DSP_BUSES = {"A": 30, "B": 18, "C": 48, "ALUMODE": 4, "CARRYINSEL": 3, "OPMODE": 7}
DSP_SINGLE = ("CARRYIN", "CEA1", "CEA2", "CEB1", "CEB2", "CEC", "CECARRYIN", "CECTRL", "CEM", "CEP",
              "RSTALLCARRYIN", "RSTALUMODE", "RSTCTRL", "RSTINMODE", "RSTA", "RSTB", "RSTC", "RSTM", "RSTP")


def dsp_instance(number, site, driven):
    """A combinational DSP48E1 at site whose listed physical pins take the given nets."""
    ports = []
    for bus, width in DSP_BUSES.items():
        bits = [driven.get(f"{bus}{index}", "1'b0") for index in reversed(range(width))]
        ports.append(f".{bus}({{{', '.join(bits)}}})")
    zero = "1'b0"
    for pin in DSP_SINGLE:
        ports.append(f".{pin}({driven.get(pin, zero)})")
    return (f'    (* BEL = "{site}/DSP48E1", keep *) DSP48E1 #(.AREG(0), .ACASCREG(0), .BREG(0), .BCASCREG(0), '
            f'.CREG(0), .MREG(0), .PREG(0), .ADREG(0), .DREG(0), .ALUMODEREG(0), .CARRYINREG(0), '
            f'.CARRYINSELREG(0), .OPMODEREG(0), .INMODEREG(0), .USE_DPORT("FALSE")) d{number} '
            f"(.CLK(clk), {', '.join(ports)}, .D(25'b0), .INMODE(5'b0), .P(dsp_p[{48 * number + 47}:{48 * number}]));")


def detour_paths(fabric, cells, source_at, sink_at, clb_int, inputs, owner, claimed, acyclic, commit, avoided,
                 rng, depth, passed, limit=None, everywhere=False):
    """Route flip-flop outputs through switches in INT tiles without LUTs (the I/O columns and the columns
    beside RAM, DSP and clock tiles) along paths of up to depth switches on each side of the chosen one.

    The one-hop pass-through search cannot reach these tiles: a CLB output enters the I/O columns only on a
    westward wire, and only an eastward wire leaves them for a LUT input. Hop distances from the flip-flop
    outputs and to the free LUT inputs are found once by breadth-first search; each path then follows
    decreasing distances through wires no other directed net holds.
    """
    downhill = {}
    for kind in ("INT_L", "INT_R"):
        table = collections.defaultdict(list)
        for dst, sources in fabric.pips[kind].items():
            for src in sources:
                table[src].append(dst)
        downhill[kind] = table

    def members(node, tile, wire):
        return fabric.members.get(node, [(tile, wire)])

    def usable(tile, wire):
        return not (wire in RESERVED and tile in clb_int)

    def forward(node):
        """(switch, next node) for every switch that a node drives."""
        tile, wire = node_home[node]
        for t, w in members(node, tile, wire):
            if t in fabric.base and usable(t, w):
                for d in downhill[t[:5]].get(w, ()):
                    if fabric.allowed(t, d, w):
                        yield (t, d, w), home(t, d)

    def backward(node):
        """(switch, previous node) for every switch that drives a node."""
        tile, wire = node_home[node]
        for t, w in members(node, tile, wire):
            if t in fabric.base:
                for src in fabric.pips[t[:5]].get(w, ()):
                    if usable(t, src) and fabric.allowed(t, w, src):
                        yield (t, w, src), home(t, src)

    node_home = {}
    for (tile, wire) in list(fabric.node_of):
        node_home.setdefault(fabric.node_of[tile, wire], (tile, wire))

    def home(tile, wire):
        node = fabric.node(tile, wire)
        node_home.setdefault(node, (tile, wire))
        return node

    source_node = {home(t, w): key for key in source_at for t, w in [key]}
    sink_node = {home(t, w): target for (t, w), target in sink_at.items()}

    def distances(starts, step):
        dist = {node: 0 for node in starts}
        frontier = list(starts)
        for level in range(1, depth + 1):
            following = []
            for node in frontier:
                for _, other in step(node):
                    if other not in dist:
                        dist[other] = level
                        following.append(other)
            frontier = following
        return dist

    from_source = distances(source_node, forward)
    to_sink = distances(sink_node, backward)

    def free(node):
        return node not in owner

    def ranked(options):
        """Hops that set the most uncovered positions first, ties in random order."""
        keyed = [(len(fabric.new_positions(*switch, claimed)), rng.random(), switch, other) for switch, other in options]
        return [(switch, other) for _, _, switch, other in sorted(keyed, reverse=True)]

    def walk_back(node, seen):
        """Switches from a flip-flop output up to node, source first."""
        if node in source_node:
            return []
        options = [(switch, other) for switch, other in backward(node)
                   if from_source.get(other, depth + 1) == from_source[node] - 1 and other not in seen
                   and (other in source_node or free(other))]
        options = ranked(options)
        for switch, other in options[:3]:
            rest = walk_back(other, seen | {other})
            if rest is not None:
                return rest + [switch]
        return None

    def walk_forward(node, seen, net):
        """Switches from node down to a free LUT input that may take net."""
        if node in sink_node:
            number, pin = sink_node[node]
            if inputs[number][pin] is None and net not in inputs[number] and acyclic(net, number):
                return []
            return None
        options = [(switch, other) for switch, other in forward(node)
                   if to_sink.get(other, depth + 1) == to_sink[node] - 1 and other not in seen and free(other)]
        options = ranked(options)
        for switch, other in options[:3]:
            rest = walk_forward(other, seen | {other}, net)
            if rest is not None:
                return [switch] + rest
        return None

    middles = sorted(tile for tile in fabric.base if tile not in clb_int and not avoided(tile))
    rng.shuffle(middles)
    if everywhere:
        # Then the INT tiles beside CLBs, whose remaining choices the one-hop searches cannot reach.
        inner = sorted(tile for tile in clb_int if not avoided(tile))
        rng.shuffle(inner)
        middles += inner
    found = 0
    for middle in middles:
        if limit is not None and found >= limit:
            break
        kind = middle[:5]
        choices = []
        for (dst, src) in fabric.bits[kind]:
            if not fabric.allowed(middle, dst, src) or not usable(middle, src):
                continue
            begin, end = fabric.node(middle, src), fabric.node(middle, dst)
            if begin not in from_source or end not in to_sink or begin == end:
                continue
            gain = fabric.new_positions(middle, dst, src, claimed)
            if gain:
                choices.append((len(gain) + rng.random() * 0.5, dst, src))
        for _, dst, src in sorted(choices, reverse=True):
            begin, end = fabric.node(middle, src), fabric.node(middle, dst)
            if not free(end) or not fabric.new_positions(middle, dst, src, claimed):
                continue
            if begin not in source_node and not free(begin):
                continue
            head = walk_back(begin, {begin, end})
            if head is None:
                continue
            first = head[0] if head else (middle, dst, src)
            net = source_at[first[0], first[2]][0]
            path_nodes = {fabric.node(t, d) for t, d, _ in head}
            tail = walk_forward(end, path_nodes | {begin, end}, net)
            if tail is None:
                continue
            path = head + [(middle, dst, src)] + tail
            nodes = [fabric.node(t, d) for t, d, _ in path]
            if len(set(nodes)) < len(nodes) or not all(free(node) for node in nodes):
                continue
            gain = set()
            for t, d, s_ in path:
                gain.update(fabric.new_positions(t, d, s_, claimed))
            number, pin = sink_node[nodes[-1]]
            commit(number, pin, net, path, nodes, gain)
            found += 1
    passed[3] += found


def generate(fabric, layout, seed, letters, ring_pin, depth2, fraction=1.0, pass_through=False, passed=None,
             hard=None, dsp_count=0, bram_count=0, lut_sources=False, deep=False, avoid=(), detour=0,
             detour_limit=None, detour_only=False, fill=False, detour_all=False):
    rng = Random(seed)

    def avoided(tile):
        """Tiles inside an --avoid box keep their wires for router2's free nets."""
        match = TILE.match(tile)
        if not match:
            return False
        x, y = int(match.group(2)), int(match.group(3))
        return any(x0 <= x <= x1 and y0 <= y <= y1 for x0, x1, y0, y1 in avoid)
    passed = passed if passed is not None else [0, 0, 0, 0]
    # Slices in CLB tiles with an INT tile at the same coordinates.
    cells, clb_of = [], {}
    for tile in sorted(fabric.grid.tiles()):
        match = TILE.match(tile)
        if not match or not match.group(1).startswith("CLB") or avoided(tile):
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
        if lut_sources:
            # LUT outputs reach the other LOGIC_OUTS mux inputs; net count + n is lut[n].
            index = outs[pins[coord][letter]]
            source_at[int_tile, prefix[int_tile[:5]][1] + str(index)] = (count + number, tile, pins[coord][letter],
                                                                          f"{tile_type[:5]}_LOGIC_OUTS{index}")
    # A LUT output feeds only LUTs ranked after its own, so the directed nets add no combinational loop.
    rank = list(range(count))
    rng.shuffle(rank)

    def acyclic(net, number):
        return net < count or rank[net - count] < rank[number]

    def net_name(net):
        return f"state[{net}]" if net < count else f"lut[{net - count}]"

    def site_start(net, origin):
        source = cells[net % count]
        if net < count:
            return [f"SITEWIRE/{source[4]}/{source[5]}Q->{origin[1]}/{origin[2]}"]
        return [f"SITEWIRE/{source[4]}/{source[5]}6LUT_O6->SITEWIRE/{source[4]}/{source[5]}",
                f"SITEWIRE/{source[4]}/{source[5]}->{origin[1]}/{origin[2]}"]

    owner = {}            # node -> net number
    # nextpnr ties the REGCLK pins of a RAMB18 without output registers through CLK_L<half>.FAN_BOUNCE5 at BRAM
    # offsets 0 and 4, as Vivado does (nextpnr-xilinx-bram18-regclk-tie.patch). A net there would leak into REGCLK
    # (hb62: Vivado found 12 fixed routes on the tied pins), so those wires stay out of every directed path.
    for tile in fabric.regclk_ties:
        for wire in ("FAN_ALT5", "FAN_BOUNCE5"):
            owner[fabric.node(tile, wire)] = -1
    hard = hard or {}
    dsp_sites = sorted(site for site, (kind, _) in hard.items() if kind == "DSP48E1")
    bram_sites = sorted(site for site, (kind, _) in hard.items() if kind != "DSP48E1")
    rng.shuffle(dsp_sites)
    rng.shuffle(bram_sites)
    dsp_sites = sorted(dsp_sites[:dsp_count])
    bram_sites = sorted(bram_sites[:bram_count])
    # nextpnr ties the RAMB18 WEBWE4 to WEBWE7 pins, which the primitive does not have, to ground through GFAN0 or
    # GFAN1 of the INT tile at BRAM offset 2. With both taken by directed paths it drove them from a LUT instead,
    # which Vivado cannot replay on its own ground tie (hb63, hb64), so both stay free at every BRAM in use.
    # The site table leaves the write enables out, so the tile comes from the BRAM's other pins (tiles every 5 rows).
    for site in bram_sites:
        side, x, y = re.fullmatch(r"(INT_[LR])_X(\d+)Y(\d+)", hard[site][1][0][1]).groups()
        for wire in ("GFAN0", "GFAN1"):
            owner[fabric.node(f"{side}_X{x}Y{int(y) // 5 * 5 + 2}", wire)] = -1
    claimed = set()
    routes = collections.defaultdict(list)
    inputs = [[None] * 6 for _ in range(count)]
    for number in range(count):
        # Reserve the ring net, so no directed input repeats it: Yosys would shrink the LUT and strand the locked
        # route at an unused pin, which Vivado ties to VCC (hb62: 12 unroutable pins, mostly A6 to D6).
        inputs[number][ring_pin] = (number - 1) % count
    directed = 0
    new_total = 0

    driver = {}           # node -> the (tile, dst, src) switch that drives it

    def free(node, net):
        return owner.get(node, net) == net

    def single_driver(path, nodes):
        """A net may reuse its own wire, but only through the switch that already drives it."""
        return all(driver.get(node, step) == step for node, step in zip(nodes, path))

    def take(path, nodes, net):
        for node, step in zip(nodes, path):
            owner[node] = net
            driver[node] = step

    def commit(number, pin, net, path, nodes, gain):
        nonlocal directed, new_total
        tile, tile_type, int_tile, coord, site, letter = cells[number]
        pins, imux, outs = layout[tile_type]
        pin_wire = pins[coord][f"{letter}{pin + 1}"]
        take(path, nodes, net)
        claimed.update(gain)
        new_total += len(gain)
        inputs[number][pin] = net
        directed += 1
        origin = source_at[path[0][0], path[0][2]]
        # Site pips at both ends let router2 adopt the arc as complete instead of rerouting it.
        routes[net].extend(site_start(net, origin))
        routes[net].append(f"{origin[1]}/{origin[2]}->{origin[1]}/{origin[3]}")
        for t, d, s in path:
            routes[net].append(f"{t}/{s}->{t}/{d}")
        routes[net].append(f"{tile}/{tile_type[:5]}_IMUX{imux[pin_wire]}->{tile}/{pin_wire}")
        routes[net].append(f"{tile}/{pin_wire}->SITEWIRE/{site}/{letter}{pin + 1}")

    # DSP inputs first: their IMUX wires have no other use, so each one is a fresh switch choice.
    dsp_driven = {site: {} for site in dsp_sites + bram_sites}
    clb_int_tiles = {cell[2] for cell in cells}
    sinks = [(site, entry) for site in dsp_sites + bram_sites for entry in hard[site][1]]
    rng.shuffle(sinks)
    for site, (pin, int_tile, sink, chain) in sinks:
        kind = int_tile[:5]
        if int_tile not in fabric.base or avoided(int_tile):
            continue
        sink_node = fabric.node(int_tile, sink)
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
                if up[2] in RESERVED and up[0] in clb_int_tiles:
                    continue
                for top in fabric.drivers(up[0], up[2]):
                    if (top[0], top[2]) in source_at:
                        options.append([top, up, (int_tile, sink, src)])
            for path in options:
                net = source_at[path[0][0], path[0][2]][0]
                if net in dsp_driven[site].values():
                    continue
                nodes = [fabric.node(t, d) for t, d, _ in path]
                if not all(free(node, net) for node in nodes) or not single_driver(path, nodes) or not free(sink_node, net):
                    continue
                gain = set(gain_last)
                for t, d, s_ in path[:-1]:
                    gain.update(fabric.new_positions(t, d, s_, claimed))
                score = len(gain) + rng.random() * 0.5
                if gain and (best is None or score > best[0]):
                    best = (score, net, path, nodes, gain)
        if best is None:
            continue
        _, net, path, nodes, gain = best
        take(path, nodes, net)
        claimed.update(gain)
        new_total += len(gain)
        directed += 1
        dsp_driven[site][pin] = net
        origin = source_at[path[0][0], path[0][2]]
        routes[net].extend(site_start(net, origin))
        routes[net].append(f"{origin[1]}/{origin[2]}->{origin[1]}/{origin[3]}")
        for t, d, s_ in path:
            routes[net].append(f"{t}/{s_}->{t}/{d}")
        routes[net].extend(chain)
        pin_wire = chain[-1].split("->")[1] if chain else f"{int_tile}/{sink}"
        routes[net].append(f"{pin_wire}->SITEWIRE/{site}/{pin}")
        passed[1] += 1
        passed[2] += len(gain)

    # LUT inputs by the INT IMUX wire that feeds them.
    sink_at = {}
    for number, (tile, tile_type, int_tile, coord, site, letter) in enumerate(cells):
        pins, imux, outs = layout[tile_type]
        for pin in range(6):
            if pin != ring_pin:
                sink_at[int_tile, prefix[int_tile[:5]][0] + str(imux[pins[coord][f"{letter}{pin + 1}"]])] = (number, pin)

    if detour:
        detour_paths(fabric, cells, source_at, sink_at, clb_int_tiles, inputs, owner, claimed, acyclic, commit,
                     avoided, rng, detour, passed, detour_limit, detour_all)

    if pass_through:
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
        if pass_through == "all":
            # Then switches in INT tiles beside CLBs, whose launches the per-input search rarely reaches.
            inner = sorted(clb_int)
            rng.shuffle(inner)
            others += inner
        for middle in others:
            if avoided(middle):
                continue
            kind = middle[:5]
            for dst, sources in fabric.pips[kind].items():
                # Ends of the wire this switch launches, in INT tiles that have LUT inputs.
                ends = [(t, w) for t, w in fabric.members.get(fabric.node(middle, dst), ())
                        if t != middle and t in clb_int]
                if not ends:
                    continue
                best = None
                for src in sources:
                    if not fabric.allowed(middle, dst, src):
                        continue
                    gain_middle = fabric.new_positions(middle, dst, src, claimed)
                    if not gain_middle:
                        continue
                    # Prefixes from a flip-flop or LUT output to the middle switch's source wire.
                    ups = []
                    for up in fabric.drivers(middle, src):
                        if (up[0], up[2]) in source_at:
                            ups.append([up])
                        elif deep and up[2] not in RESERVED:
                            ups += [[top, up] for top in fabric.drivers(up[0], up[2]) if (top[0], top[2]) in source_at]
                    if not ups:
                        continue
                    for end_tile, end_wire in ends:
                        for sink in imux_downhill[end_tile[:5]].get(end_wire, ()):
                            if not fabric.allowed(end_tile, sink, end_wire):
                                continue
                            target = sink_at.get((end_tile, sink))
                            if target is None or inputs[target[0]][target[1]] is not None:
                                continue
                            for prefix_path in ups:
                                net = source_at[prefix_path[0][0], prefix_path[0][2]][0]
                                if net in inputs[target[0]] or not acyclic(net, target[0]):
                                    continue
                                path = prefix_path + [(middle, dst, src), (end_tile, sink, end_wire)]
                                nodes = [fabric.node(t, d) for t, d, _ in path]
                                if len(set(nodes)) < len(nodes):
                                    continue
                                if not all(free(node, net) for node in nodes) or not single_driver(path, nodes):
                                    continue
                                gain = set(gain_middle)
                                for t, d, s in path:
                                    if (t, d, s) != (middle, dst, src):
                                        gain.update(fabric.new_positions(t, d, s, claimed))
                                score = len(gain_middle) * 4 + len(gain) + rng.random() * 0.5
                                if best is None or score > best[0]:
                                    best = (score, target, net, path, nodes, gain)
                if best is not None:
                    _, (number, pin), net, path, nodes, gain = best
                    commit(number, pin, net, path, nodes, gain)
                    passed[0] += 1

    order = [] if detour_only else list(range(count))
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
                if (sink, src) not in fabric.bits[kind] or not fabric.allowed(int_tile, sink, src):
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
                        elif depth2 and up_src not in RESERVED and (deep or (
                                up_tile == int_tile and up_src.startswith(("FAN_ALT", "BYP_ALT")))):
                            for top_tile, top_dst, top_src in fabric.drivers(up_tile, up_src):
                                if (deep or top_tile == up_tile) and (top_tile, top_src) in source_at:
                                    options.append([(top_tile, top_dst, top_src), (up_tile, up_dst, up_src),
                                                    (int_tile, sink, src)])
                for path in options:
                    net = source_at[path[0][0], path[0][2]][0]
                    if net in inputs[number] or not acyclic(net, number):
                        continue
                    nodes = [fabric.node(t, d) for t, d, _ in path]
                    if len(set(nodes)) < len(nodes):
                        continue
                    if not all(free(node, net) for node in nodes) or not single_driver(path, nodes) or not free(sink_node, net):
                        continue
                    gain = set(gain_last)
                    for t, d, s in path[:-1]:
                        gain.update(fabric.new_positions(t, d, s, claimed))
                    score = len(gain) + rng.random() * 0.5
                    if (gain or fill) and (best is None or score > best[0]):
                        best = (score, net, path, nodes, gain)
            if best is None:
                continue
            _, net, path, nodes, gain = best
            commit(number, pin, net, path, nodes, gain)

    lines = ["module dense_routing_probe(input wire clk, switch0, switch1, output wire [3:0] led);",
             f"    wire [{count - 1}:0] state, lut;"]
    if dsp_sites:
        lines.append(f"    wire [{48 * len(dsp_sites) - 1}:0] dsp_p;")
        for number, site in enumerate(dsp_sites):
            driven = {pin: net_name(net) for pin, net in dsp_driven[site].items()}
            # Pins without a useful directed path still take a flip-flop, so every IMUX-fed pin is routed.
            for pin, *_ in hard[site][1]:
                driven.setdefault(pin, f"state[{rng.randrange(count)}]")
            lines.append(dsp_instance(number, site, driven))
    if bram_sites:
        lines.append(f"    wire [{16 * len(bram_sites) - 1}:0] bram_do;")
        for number, site in enumerate(bram_sites):
            driven = {pin: net_name(net) for pin, net in dsp_driven[site].items()}
            for pin, *_ in hard[site][1]:
                driven.setdefault(pin, f"state[{rng.randrange(count)}]")
            # Write enables stay tied to 0: driven from flip-flops, fasm2bels paired the logical WEBWE bits with
            # other physical pins than nextpnr did, and Vivado found the fixed routes on the wrong pins (hb63).
            lines.append(bram_instance(number, site, driven))
    nearby = collections.defaultdict(list)
    for number, cell in enumerate(cells):
        match = TILE.match(cell[0])
        nearby[match.group(2), int(match.group(3))].append(number)
    for number, (tile, tile_type, int_tile, coord, site, letter) in enumerate(cells):
        nets = inputs[number]
        nets[ring_pin] = (number - 1) % count
        names = [net_name(net) if net is not None else None for net in nets]
        spare = [n for n in range(6) if names[n] is None]
        for pin in spare:
            # Nearby flip-flops keep the free nets short, so they do not crowd the locked switches.
            for _ in range(20):
                match = TILE.match(tile)
                x, y = match.group(2), int(match.group(3)) + rng.randint(-2, 2)
                pool = nearby.get((x, y)) or [rng.randrange(count)]
                candidate = f"state[{rng.choice(pool)}]"
                if candidate not in names:
                    break
            while candidate in names:
                candidate = f"state[{rng.randrange(count)}]"
            names[pin] = candidate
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
        taps += [f"dsp_p[{48 * number}]" for number in range(output, len(dsp_sites), 4)]
        taps += [f"bram_do[{16 * number}]" for number in range(output, len(bram_sites), 4)]
        lines.append(f"    assign led[{output}] = " + " ^ ".join(taps) + ";")
    lines += ["endmodule", ""]
    fixed = []
    for net in sorted(routes):
        for pip in dict.fromkeys(routes[net]):
            fixed.append(f"{net_name(net)} {pip}")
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
    parser.add_argument("--pass-through", nargs="?", const="all", choices=("hard", "all"),
                        help="first route flip-flop outputs through switches in INT tiles without LUTs, "
                             "then (default 'all') through those beside CLBs too; 'hard' stops after the first")
    parser.add_argument("--hard-inputs", type=Path, help="DSP and RAM input table from vivado/DumpHardBlockInputs.java")
    parser.add_argument("--dsps", type=int, default=0, help="DSP48E1 sites to fill, chosen at random (part limit 90)")
    parser.add_argument("--brams", type=int, default=0, help="RAMB18 sites to fill, chosen at random (part limit 100)")
    parser.add_argument("--lut-sources", action="store_true",
                        help="also direct LUT outputs (acyclic by a random ranking), not only flip-flop outputs")
    parser.add_argument("--deep", action="store_true",
                        help="allow two switches before the chosen one, so switches fed by other wires' ends are reached")
    parser.add_argument("--avoid", action="append", default=[], metavar="X0:X1:Y0:Y1",
                        help="leave the tiles in this box (inclusive tile coordinates) to router2; repeatable")
    parser.add_argument("--detour", type=int, default=0, metavar="N",
                        help="first route through switches in INT tiles without LUTs along paths of up to N "
                             "switches before and after the chosen one")
    parser.add_argument("--fill", action="store_true",
                        help="direct every LUT input that has a short path, with or without new positions: "
                             "router2 stalls when it must route most LUT inputs itself")
    parser.add_argument("--detour-all", action="store_true",
                        help="after the tiles without LUTs, take detours through the INT tiles beside CLBs too")
    parser.add_argument("--detour-limit", type=int, help="stop after this many detour paths")
    parser.add_argument("--detour-only", action="store_true",
                        help="leave the LUT inputs that no detour or hard-block path uses to router2")
    parser.add_argument("--no-bounce", action="store_true", help="only direct and one-launch paths")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if set(args.letters) - set("ABCD") or len(set(args.letters)) != len(args.letters):
        parser.error("--letters takes distinct positions from ABCD")
    database = Database(str(xc7target.database(args.openxc7)), PART)
    uncovered = load_uncovered(args.ledger)
    for run in args.covered_build:
        subtract_build(uncovered, run)
    fabric = Fabric(database, uncovered, load_nodes(args.nodes))
    layout = clb_layout(Path(database.db_root))
    passed = [0, 0, 0, 0]
    cells, source, fixed, directed, new_total = generate(fabric, layout, args.seed, args.letters, args.ring_pin,
                                                          not args.no_bounce, args.fraction,
                                                          args.pass_through, passed,
                                                          load_hard_inputs(args.hard_inputs) if args.hard_inputs else None,
                                                          args.dsps, args.brams, args.lut_sources, args.deep,
                                                          [tuple(map(int, box.split(":"))) for box in args.avoid],
                                                          args.detour, args.detour_limit, args.detour_only, args.fill,
                                                          args.detour_all)
    args.output.mkdir()
    (args.output / "probe.v").write_text(source)
    (args.output / "fixed-routes.txt").write_text(fixed)
    (args.output / "placements.tsv").write_text(
        "site\tbel\n" + "".join(f"{cell[4]}\t{cell[5]}6LUT\n" for cell in cells))
    print(f"Prepared {len(cells)} LUT and flip-flop pairs; {directed} inputs directed through choices "
          f"that would set {new_total} positions without evidence ({passed[0]} pass-through paths; "
          f"{passed[1]} DSP and RAM inputs set {passed[2]}; {passed[3]} detours)")


if __name__ == "__main__":
    main()
