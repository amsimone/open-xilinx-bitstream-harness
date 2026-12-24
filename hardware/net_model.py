#!/usr/bin/env python3
"""Wire delays from the electrical data of the Project X-Ray database, without Vivado.

net_model.py <nets.tsv>... --database <prjxray-db/artix7> --part xc7a50t      compare with Vivado's delays from net_delays.tcl

A net is a tree of wires. A buffered switch adds its own delay and drives everything behind it, up to the next buffers, through its
resistance (Elmore delay). Wires share their capacitance between both ends, and branches without a use still count as load.
"""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re

CORNERS = ("fast min", "fast max", "slow min", "slow max")  # the order in the database
ZERO = (0.0,) * 5  # the four corners, and a fifth value that holds only the part of resistance and capacitance
# Vivado weights the resistance of a wire less than the Elmore formula does: against its own capacitance, against the wires behind it and
# against the switches behind it. Fitted to 6020 endpoints of two designs. DRIVE is the weight of a switch or an output pin.
OWN, WIRES, TAPS, DRIVE = 0.856, 0.834, 0.67, 1.007
ROUNDING = -0.5  # Vivado cuts to whole picoseconds
# The long vertical wires follow a table instead: ps by the distance in tiles between driver and tap, and the same with the clock row
# in between. Fitted to the differences that were left.
LONG = {"LV": ({0: 23.5, 9: 29.5, 18: 37.5}, {0: 23.5, 9: 50.5, 18: 65.5}), "LVB": ({0: -20.0, 12: -13.0}, {0: -20.0, 12: 9.5})}


def numbers(delay):
    return (*(1000 * float(x) for x in delay), 0.0) if delay else ZERO


class Network:
    """Wires, switches and site pins of one device."""

    def __init__(self, database, part):
        self.grid = json.loads((database / part / "tilegrid.json").read_text())
        self.at = {(tile["grid_x"], tile["grid_y"]): name for name, tile in self.grid.items()}
        self.database, self.types, self.joined = database, {}, defaultdict(list)
        for entry in json.loads((database / part / "tileconn.json").read_text()):
            (a, b), (dx, dy) = entry["tile_types"], entry["grid_deltas"]
            for one, two in entry["wire_pairs"]:
                self.joined[a, one].append((dx, dy, b, two))
                self.joined[b, two].append((-dx, -dy, a, one))

    def kind(self, name):
        if name not in self.types:
            data = json.loads((self.database / f"tile_type_{name}.json").read_text())
            pins = {}
            for site in data["sites"]:
                for pin in site["site_pins"].values():
                    if pin:
                        pins[pin["wire"]] = pin
            wires = {wire: (float(x["res"]), float(x["cap"])) for wire, x in data["wires"].items() if x}
            pips = {}
            for pip in data["pips"].values():
                forward, back = pip["src_to_dst"], pip["dst_to_src"]
                for a, b, way in ((pip["src_wire"], pip["dst_wire"], forward), (pip["dst_wire"], pip["src_wire"], back)):
                    pips.setdefault((a, b), (bool(int(pip["is_pass_transistor"])), numbers(way["delay"]), float(way["in_cap"] or 0), float(way["res"] or 0)))
            self.types[name] = wires, pips, pins
        return self.types[name]

    def around(self, wire):
        """The wires in other tiles that this wire continues into."""
        tile, name = wire
        place = self.grid[tile]
        for dx, dy, other, two in self.joined.get((place["type"], name), ()):
            there = self.at.get((place["grid_x"] + dx, place["grid_y"] + dy))
            if there and self.grid[there]["type"] == other:
                yield there, two

    def delays(self, root, pips):
        """{wire: delays in ps at the four corners, and the RC part} for a net from its first wire and its switches [(tile, wire, wire, both ways)].

        For the wire of an input pin the delay contains the pin itself."""
        used = defaultdict(list)
        for tile, a, b, both in pips:
            used[tile, a].append((tile, b))
            if both:
                used[tile, b].append((tile, a))
        result, seen = {}, {root}
        wires, _, pins = self.kind(self.grid[root[0]]["type"])
        pin = pins.get(root[1], {})
        # (first wire, delay so far, drive resistance)
        stages = [(root, numbers(pin.get("delay")), float(pin.get("res") or 0))]
        while stages:
            start, before, drive = stages.pop()
            # Collect the tree of this stage in order, each wire after its parent.
            order, links, stack = [], {start: (None, 0.0)}, [start]
            load, next_stages = defaultdict(float), []
            while stack:
                wire = stack.pop()
                order.append(wire)
                kinds = self.kind(self.grid[wire[0]]["type"])
                for other in self.around(wire):
                    if other not in seen:
                        seen.add(other)
                        links[other] = wire, 0.0
                        stack.append(other)
                for other in used.get(wire, ()):
                    if other in seen:
                        continue
                    seen.add(other)
                    passing, delay, cap, resistance = kinds[1][wire[1], other[1]]
                    if other[1].endswith("MUX") and other[1] in kinds[2]:
                        # A LUT that also leaves through the mux output. The database calls this a wire, but the output has its own driver.
                        passing, cap, resistance = False, 0.0, float(kinds[2][other[1]]["res"])
                    if passing:
                        links[other] = wire, resistance
                        stack.append(other)
                    else:
                        load[wire] += cap
                        next_stages.append((wire, other, delay, resistance))
                if wire != root and wire[1] in kinds[2]:
                    load[wire] += float(kinds[2][wire[1]].get("cap") or 0)
            own = {wire: self.kind(self.grid[wire[0]]["type"])[0].get(wire[1], (0.0, 0.0)) for wire in order}
            taps, behind = defaultdict(float), defaultdict(float)  # capacitance of the switches and of the wires behind each wire
            for wire in reversed(order):
                taps[wire] += load[wire]
                parent = links[wire][0]
                if parent:
                    taps[parent] += taps[wire]
                    behind[parent] += behind[wire] + own[wire][1]
            elmore = {}
            for wire in order:
                parent, series = links[wire]
                resistance, cap = own[wire]
                into = elmore[parent] if parent else DRIVE * drive * (taps[start] + behind[start] + own[start][1]) / 1000
                elmore[wire] = into + (series * (taps[wire] + behind[wire] + cap) + resistance * (TAPS * taps[wire] + WIRES * behind[wire] + OWN * cap / 2)) / 1000
            long = re.fullmatch(r"(LVB?)(?:_L)?(\d+)", start[1])
            if long:
                for wire in order:
                    tap = re.fullmatch(r"(LVB?)(?:_L)?(\d+)", wire[1])
                    if tap:
                        x = wire
                        while x and not self.grid[x[0]]["type"].startswith(("HCLK", "BRKH")):
                            x = links[x][0]
                        table = LONG[long[1]][x is not None]
                        elmore[wire] = table.get(abs(int(tap[2]) - int(long[2])), 0.0)
            for wire in order:
                pin = self.kind(self.grid[wire[0]]["type"])[2].get(wire[1])
                own_delay = numbers(pin["delay"]) if pin and wire != root else ZERO
                result[wire] = tuple(b + elmore[wire] + d for b, d in zip(before, own_delay))
            stages += [(other, tuple(b + elmore[wire] + d for b, d in zip(before, delay)), resistance) for wire, other, delay, resistance in next_stages]
        return result


def nets(path):
    """(net, [(tile, wire, wire, both ways)], first wire, [(wire, pin, (slow max, slow min, fast max, fast min))])"""
    def finish(name, pips, sinks):
        """Turn every switch away from the source. Vivado lists a two-way switch in one fixed direction."""
        way = lambda pip: re.fullmatch(r"([^/]+)/[^.]+\.(.+?)(<<->>|->>|->)(.+)", pip).groups()
        after, heads, both = defaultdict(list), set(), set()
        for tail, head, pip in pips:
            tile, a, arrow, b = way(pip)
            after[tail].append((head, (tile, a, b, False)))
            if arrow == "<<->>":
                after[head].append((tail, (tile, b, a, False)))
                both |= {tail, head}
            else:
                heads.add(head)
        roots = {tail for tail, _, pip in pips if tail not in heads | both}
        if len(roots) == 1:
            root = roots.pop()
            split, seen, stack = [], {root}, [root]
            while stack:
                for node, pip in after[stack.pop()]:
                    if node not in seen:
                        seen.add(node)
                        split.append(pip)
                        stack.append(node)
            yield name, split, tuple(root.split("/")), sinks
    name = None
    for line in path.open():
        kind, *f = line.rstrip("\n").split("\t")
        if kind == "N":
            if name:
                yield from finish(name, pips, sinks)
            name, pips, sinks = f[0], [], []
        elif kind == "P":
            pips.append(f)
        else:
            sinks.append((tuple(f[0].split("/")), f[1], tuple(float(x) for x in f[2:6])))
    yield from finish(name, pips, sinks)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("nets", type=Path, nargs="+")
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--part", required=True, help="folder of the grid, such as xc7a50t for the xc7a35t")
    parser.add_argument("--worst", type=int, default=0)
    args = parser.parse_args()
    network = Network(args.database, args.part)
    for path in args.nets:
        errors, missing, worst = [[] for _ in range(4)], 0, []
        for name, pips, root, sinks in nets(path):
            delays = network.delays(root, pips)
            for wire, pin, truth in sinks:
                if wire not in delays:
                    missing += 1
                    continue
                for corner, vivado in enumerate(reversed(truth)):
                    errors[corner].append(delays[wire][corner] + ROUNDING - vivado)
                worst.append((round(delays[wire][3] + ROUNDING - truth[0], 1), truth[0], pin, "/".join(wire), len(pips)))
        print(f"{path.stem}: {len(errors[0])} endpoints, {missing} not reached")
        for corner, values in zip(CORNERS, errors):
            size = sorted(map(abs, values))
            print(f"  {corner}: median error {size[len(size) // 2]:.1f} ps, 95% under {size[int(0.95 * len(size))]:.1f}, largest {size[-1]:.1f}, mean {sum(values) / len(values):+.1f}")
        for entry in sorted(worst, key=lambda x: -abs(x[0]))[:args.worst]:
            print("   ", *entry)


if __name__ == "__main__":
    main()
