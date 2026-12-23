#!/usr/bin/env python3
"""Generate designs that pin random choices of the clock network, for random_probe.tcl and the part in XC7_PART.

Global buffers get random sites and sources: clock manager outputs of their half of the device, clock pads, a neighbouring
buffer or the fabric. Row buffers get random sites and are fed by a global buffer or by a clock manager of their own row.
Every row buffer clocks registers, also in I/O pins. Clock managers use internal feedback or a global or row buffer. Some row buffers also feed a clock manager of their row or a global
buffer. Regional and I/O clock buffers get random dividers, sources and loads. check_routes.py compares the resulting pips with the database.
"""

import argparse
import json
from pathlib import Path
import re

from generate_hard_block_probes import BOARDS, Design
from generate_io_logic_probes import read_pads
from verify_upstream_update import database
import xc7target


def generate(folder, seed, grid, package_pins):
    d = Design(f"clock-routing-{seed}", xc7target.PART)
    r, half, managers = d.random, {}, {}
    for tile in grid.values():
        for site in tile["sites"]:
            if site.startswith("BUFHCE_") and tile["type"].startswith("CLK_HROW_"):
                half[int(site.rsplit("Y", 1)[1]) // 12] = tile["type"][9:12]
            if site.startswith("MMCME2_ADV_"):
                x, y = map(int, re.search(r"X(\d+)Y(\d+)", site).groups())
                managers[x, y] = []
    # A pad reaches the clock row of its own region through its clock-capable pins.
    regions = {}
    for line in package_pins.splitlines()[1:]:
        pin, _, site, _, function = line.split(",")
        place = re.fullmatch(r"IOB_X(\d+)Y(\d+)", site)
        if place and re.search(r"P_T\d(_AD\d+P)?_[SM]RCC", function) and pin not in BOARDS[d.part]["ports"].values():
            regions.setdefault((int(place[1]), int(place[2]) // 50), []).append(pin)
    used, sources = set(), {name: [] for name in set(half.values())}
    for (x, y), pins in regions.items():
        for pin in r.sample(pins, min(len(pins), 3)):
            name = f"clock_pad_{pin.lower()}"
            used.add(pin)
            d.ports.append(f"input wire {name}")
            d.pins += [f"set_property -dict {{PACKAGE_PIN {pin} IOSTANDARD LVCMOS33}} [get_ports {name}]", f"create_clock -period 50 [get_ports {name}]",
                       f"set_property CLOCK_DEDICATED_ROUTE ANY_CMT_COLUMN [get_nets -quiet {name}_in]"]
            d.body.append(f"    wire {name}_in; IBUF {name}_ibuf (.I({name}), .O({name}_in));")
            sources[half[y]].append(f"{name}_in")
    external = 0
    for x, y in managers:
        for kind, count in (("MMCME2_ADV", 7), ("PLLE2_ADV", 6)):
            name, big = f"{kind[:4].lower()}_{x}_{y}", kind.startswith("MMCM")
            d.wire(f"{name}_fb", observe=False)
            loop = d.wire(f"row_source_{kind[0]}_{x}_{y}", observe=False)
            feedback = r.choice(["internal", "BUFG", "BUFH"])
            if feedback == "BUFG" and external == 3:
                feedback = "BUFH"
            back = f"{name}_fb"
            if feedback != "internal":
                back = d.wire(f"{name}_back", observe=False)
                external += feedback == "BUFG"
                d.body.append(f"    (* DONT_TOUCH = \"TRUE\" *) {feedback} {name}_feedback (.I({name}_fb), .O({back}));")
            pins = {"CLKIN1": loop if r.random() < 0.7 else "clock", "CLKIN2": "1'b0", "CLKINSEL": "1'b1", "RST": "1'b0", "PWRDWN": "1'b0", "CLKFBOUT": f"{name}_fb", "CLKFBIN": back}
            for n in range(count):
                if r.random() < 0.8:
                    pins[f"CLKOUT{n}"] = d.wire(f"{name}_{n}", observe=False)
                    managers[x, y].append(f"{name}_{n}")
            s = {"CLKIN1_PERIOD": 20.0, "CLKFBOUT_MULT_F" if big else "CLKFBOUT_MULT": 16.0 if big else 20} | {f"CLKOUT{n}_DIVIDE" + ("_F" if big and not n else ""): 100.0 if big and not n else 100 for n in range(count)}
            d.cell(kind, name, s, pins, site=f"{kind}_X{x}Y{y}")
        sources[half[y]] += managers[x, y]
    for name in set(half.values()):
        sources[name] += [d.wire(f"row_to_global_{name}_{n}", observe=False) for n in range(3)]
    # Global buffers: 0-15 in the lower half, 16-31 in the upper half. Two are left for the clocks of the design.
    globals_, taken = [], {name: r.sample(nets, len(nets)) for name, nets in sources.items()}
    for number in r.sample([n for n in range(32)], 24):
        side = "BOT" if number < 16 else "TOP"
        nets = taken.get(side, [])
        first = nets.pop() if nets and r.random() < 0.8 else d.state()
        neighbour = number // 16 * 16 + (number + r.choice([1, 15])) % 16
        second = r.choice([d.state(), f"global_{neighbour}", first]) if neighbour in globals_ else r.choice([d.state(), first])
        pair = [first, second] if r.random() < 0.5 else [second, first]
        d.wire(f"global_{number}", observe=False)
        d.cell("BUFGCTRL", f"global_buffer_{number}", {"INIT_OUT": 0, "PRESELECT_I0": "FALSE", "PRESELECT_I1": "FALSE"},
               {"I0": pair[0], "I1": pair[1], "O": f"global_{number}"} | {pin: d.state() for pin in ("S0", "S1", "CE0", "CE1", "IGNORE0", "IGNORE1")}, site=f"BUFGCTRL_X0Y{number}")
        globals_.append(number)
    region_pads = {}
    for (x, y), pins in regions.items():
        for pin in pins:
            if f"clock_pad_{pin.lower()}" in " ".join(d.ports):
                region_pads.setdefault((x, y), []).append(f"clock_pad_{pin.lower()}_in")
    crossing = {name: 0 for name in set(half.values())}
    pads = [pair for pair in read_pads(package_pins.splitlines(), set(BOARDS[d.part]["ports"].values()) | used)]
    # The clock rates mean nothing here: only the routes are compared, and no board is to load these designs.
    d.pins.append("set_property SEVERITY {Warning} [get_drc_checks {PDRC-29 PDRC-30 PDRC-34 PDRC-38 PDRC-39 PDRC-43 AVAL-46 REQP-161}]")
    driven = set()
    for row in half:
        for side in (0, 1):
            local = [net for x in (0, 1) for net in managers.get((x, row), [])]
            r.shuffle(local)
            nearby = [pad for pair in pads for pad in pair if pad and re.fullmatch(rf"IOB_X{side}Y(\d+)", pad["site"]) and int(pad["site"].rsplit("Y", 1)[1]) // 50 == row]
            nearby = r.sample(nearby, min(len(nearby), 22))
            # At most 12 clocks per region, where Vivado counts a global clock and the row buffer it feeds as two.
            chosen = r.sample(globals_, 5)
            feeds, block = chosen[:2] + local[:3], f"region_{side}_{row}"
            d.pins.append(f"create_pblock {block}; resize_pblock {block} -add CLOCKREGION_X{side}Y{row}")
            for lane, feed in [*zip(r.sample(range(12), len(feeds)), feeds), *((None, number) for number in chosen[2:])]:
                net = f"row_{side}_{row}_{lane}" if lane is not None else f"direct_{side}_{row}_{feed}"
                d.wire(net, observe=False)
                if lane is None:
                    d.body.append(f"    assign {net} = global_{feed};")
                else:
                    d.cell("BUFHCE", f"{net}_buffer", {"CE_TYPE": r.choice(["SYNC", "ASYNC"]), "INIT_OUT": r.choice([0, 1])}, {"I": feed if isinstance(feed, str) else f"global_{feed}", "CE": d.state(), "O": net}, site=f"BUFHCE_X{side}Y{12 * row + lane}")
                d.pins.append(f"add_cells_to_pblock {block} [get_cells {{{net}_r_reg[*]}}]")
                d.body.append(f"    (* DONT_TOUCH = \"TRUE\" *) reg [5:0] {net}_r = 0; always @(posedge {net}) {net}_r <= {{{net}_r[4:0], {d.state()}}};")
                d.outputs.append(f"{net}_r[5]")
                if lane is not None and feed in chosen and (side, row) in managers and r.random() < 0.7:
                    target = f"row_source_{'MP'[feeds.index(feed)]}_{side}_{row}"
                    d.body.append(f"    assign {target} = {net};")
                    driven.add(target)
                elif lane is not None and feed in chosen and crossing[half[row]] < 3:
                    d.body.append(f"    assign row_to_global_{half[row]}_{crossing[half[row]]} = {net};")
                    crossing[half[row]] += 1
                for n in range(2):
                    if not nearby:
                        break
                    pad, port = nearby.pop(), f"{net}_pad{n}"
                    way = r.choice(["in", "out"])
                    d.ports.append(f"{'input' if way == 'in' else 'output'} wire {port}")
                    d.pins.append(f"set_property -dict {{PACKAGE_PIN {pad['pin']} IOSTANDARD LVCMOS33}} [get_ports {port}]")
                    if way == "in":
                        d.body.append(f"    wire {port}_i; IBUF {port}_b (.I({port}), .O({port}_i)); (* IOB = \"TRUE\", DONT_TOUCH = \"TRUE\" *) FDRE {port}_f (.C({net}), .CE(1'b1), .R(1'b0), .D({port}_i), .Q({d.wire(f'{port}_q')}));")
                    else:
                        d.body.append(f"    wire {port}_o; OBUF {port}_b (.O({port}), .I({port}_o)); (* IOB = \"TRUE\", DONT_TOUCH = \"TRUE\" *) FDRE {port}_f (.C({net}), .CE(1'b1), .R(1'b0), .D({d.state()}), .Q({port}_o));")
            for n in range(4 if nearby or region_pads.get((side, row)) else 0):
                own = region_pads.get((side, row), [])
                source, net = r.choice(own + [d.state()] * 2), f"regional_{side}_{row}_{n}"
                d.wire(net, observe=False)
                divide = r.choice(["BYPASS", "1", "2", "3", "4", "5", "6", "7", "8"])
                d.cell("BUFR", f"{net}_buffer", {"BUFR_DIVIDE": divide}, {"I": source, "O": net} | ({"CE": "1'b1", "CLR": "1'b0"} if divide == "BYPASS" else {"CE": d.state(), "CLR": d.state()}), site=f"BUFR_X{side}Y{4 * row + n}")
                d.body.append(f"    (* DONT_TOUCH = \"TRUE\" *) reg [7:0] {net}_r = 0; always @(posedge {net}) {net}_r <= {{{net}_r[6:0], {d.state()}}};")
                d.pins.append(f"add_cells_to_pblock {block} [get_cells {{{net}_r_reg[*]}}]")
                d.outputs.append(f"{net}_r[7]")
                if nearby:
                    pad, port = nearby.pop(), f"{net}_pad"
                    d.ports.append(f"output wire {port}")
                    d.pins.append(f"set_property -dict {{PACKAGE_PIN {pad['pin']} IOSTANDARD LVCMOS33}} [get_ports {port}]")
                    d.body.append(f"    wire {port}_o; OBUF {port}_b (.O({port}), .I({port}_o)); (* IOB = \"TRUE\", DONT_TOUCH = \"TRUE\" *) FDRE {port}_f (.C({net}), .CE(1'b1), .R(1'b0), .D({d.state()}), .Q({port}_o));")
    for (x, y) in managers:
        for kind in "MP":
            if f"row_source_{kind}_{x}_{y}" not in driven:
                d.body.append(f"    assign row_source_{kind}_{x}_{y} = clock;")
    for name, count in crossing.items():
        for n in range(count, 3):
            d.body.append(f"    assign row_to_global_{name}_{n} = {d.state()};")
    d.write(folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=Path)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--seeds", type=int, nargs="+", required=True)
    args = parser.parse_args()
    family = xc7target.family()
    grid = json.loads(database(args.repository, args.revision, f"{xc7target.fabric(args.openxc7)}/tilegrid.json", family))
    pins = database(args.repository, args.revision, f"{xc7target.PART}/package_pins.csv", family)
    args.run.mkdir(exist_ok=True)
    for seed in args.seeds:
        generate(args.run / f"routing-{seed}", seed, grid, pins)


if __name__ == "__main__":
    main()
