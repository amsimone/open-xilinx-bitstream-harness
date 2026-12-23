#!/usr/bin/env python3
"""Generate one design that drives every clock source of the part in XC7_PART, as the start for force_routes.tcl.

All clock-capable pads, clock manager outputs, and global, row, regional and I/O clock buffers are in use. The outputs have no
loads: the design is to be placed and its nets routed by force_routes.tcl.
"""

import argparse
import json
from pathlib import Path
import re

from generate_hard_block_probes import BOARDS, Design
from verify_upstream_update import database
import xc7target


def generate(folder, grid, package_pins):
    d = Design("clock-sources", xc7target.PART)
    sites = {site for tile in grid.values() for site in tile["sites"]}
    pads = {}
    for line in package_pins.splitlines()[1:]:
        pin, _, site, _, function = line.split(",")
        place = re.fullmatch(r"IOB_X(\d+)Y(\d+)", site)
        if place and re.search(r"P_T\d(_AD\d+P)?_[SM]RCC", function) and pin not in BOARDS[d.part]["ports"].values():
            name = f"clock_pad_{pin.lower()}"
            d.ports.append(f"input wire {name}")
            d.pins.append(f"set_property -dict {{PACKAGE_PIN {pin} IOSTANDARD LVCMOS33}} [get_ports {name}]")
            d.body.append(f"    (* DONT_TOUCH = \"TRUE\" *) wire {name}_in; (* DONT_TOUCH = \"TRUE\" *) IBUF {name}_ibuf (.I({name}), .O({name}_in));")
            pads.setdefault((int(place[1]), int(place[2]) // 50), []).append(f"{name}_in")

    def cell(kind, site, pins, settings=""):
        name = site.lower()
        wires = {pin: f"{name}_{pin.lower()}" for pin, value in pins.items() if value is None}
        for wire in wires.values():
            d.body.append(f"    (* DONT_TOUCH = \"TRUE\" *) wire {wire};")
        ports = ", ".join(f".{pin}({wires.get(pin, value)})" for pin, value in pins.items())
        d.body.append(f"    (* DONT_TOUCH = \"TRUE\", LOC = \"{site}\" *) {kind} {settings} cell_{name} ({ports});")

    for site in sorted(sites):
        kind, place = site.rsplit("_", 1)
        x, y = map(int, re.fullmatch(r"X(\d+)Y(\d+)", place).groups())
        if kind == "MMCME2_ADV":
            back = f"{site.lower()}_clkfbout"
            cell("MMCME2_ADV", site, {"CLKIN1": "clock", "CLKIN2": "1'b0", "CLKINSEL": "1'b1", "RST": "1'b0", "PWRDWN": "1'b0", "CLKFBOUT": None, "CLKFBIN": back, "CLKFBOUTB": None}
                 | {f"CLKOUT{n}": None for n in range(7)} | {f"CLKOUT{n}B": None for n in range(4)}, "#(.CLKIN1_PERIOD(20.0), .CLKFBOUT_MULT_F(16.0))")
        elif kind == "PLLE2_ADV":
            back = f"{site.lower()}_clkfbout"
            cell("PLLE2_ADV", site, {"CLKIN1": "clock", "CLKIN2": "1'b0", "CLKINSEL": "1'b1", "RST": "1'b0", "PWRDWN": "1'b0", "CLKFBOUT": None, "CLKFBIN": back} | {f"CLKOUT{n}": None for n in range(6)}, "#(.CLKIN1_PERIOD(20.0), .CLKFBOUT_MULT(20))")
        elif kind == "BUFGCTRL" and y not in (0, 1, 16, 17):
            cell("BUFGCTRL", site, {"I0": d.state(), "I1": d.state(), "S0": "1'b1", "S1": "1'b0", "CE0": "1'b1", "CE1": "1'b0", "IGNORE0": "1'b0", "IGNORE1": "1'b0", "O": None})
        elif kind == "BUFHCE" and y % 12 < 6:
            cell("BUFHCE", site, {"I": d.state(), "CE": "1'b1", "O": None})
    # Vivado places the buffers that go with each pad.
    for net in (net for nets in pads.values() for net in nets):
        for kind, rest in (("BUFIO", ""), ("BUFR", ", .CE(1'b1), .CLR(1'b0)")):
            d.body.append(f"    (* DONT_TOUCH = \"TRUE\" *) wire {net}_{kind.lower()}; (* DONT_TOUCH = \"TRUE\" *) {kind} cell_{net}_{kind.lower()} (.I({net}), .O({net}_{kind.lower()}){rest});")
    d.write(folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    family = xc7target.family()
    generate(args.folder, json.loads(database(args.repository, args.revision, f"{xc7target.fabric(args.openxc7)}/tilegrid.json", family)),
             database(args.repository, args.revision, f"{xc7target.PART}/package_pins.csv", family))


if __name__ == "__main__":
    main()
