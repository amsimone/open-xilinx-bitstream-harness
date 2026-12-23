#!/usr/bin/env python3
"""Generate random designs with the XADC or the Zynq processing system (PS7) of the part in XC7_PART, for random_probe.tcl.

xadc: random INIT registers, clock inversions and routing, and auxiliary analog inputs on random pads.
ps: random fabric connections of the PS7 interfaces; the processor's own pins stay unconnected. The PS7 has no parameters.
"""

import argparse
import json
from pathlib import Path
import re

from generate_hard_block_probes import BOARDS, Design
import xc7target


def cell_ports(library, primitive):
    """Ports {name: (direction, width)} of one module in Vivado's unisim_comp.v."""
    body = re.search(rf"^module {primitive}\b.*?^endmodule", library.read_text(), re.M | re.S)[0]
    return {name: (way, int(width or 0) + 1) for way, width, name in re.findall(r"^\s*(input|output|inout)\s*(?:\[(\d+):0\])?\s*(\w+)\s*;", body, re.M)}


def connect(d, ports, prefix, clocks, fixed=()):
    result, sources = {}, list(clocks)  # the EMIO clocks have no clock pins, so they come from registers
    for name, (way, width) in ports.items():
        if way == "inout" or name in fixed:
            continue
        if way == "output":
            if d.random.random() < 0.6:
                result[name] = d.wire(f"{prefix}_{name}", width)
        elif re.search(r"(ACLK|DCLK|CONVSTCLK)$", name):
            if d.random.random() < 0.7:
                picks = [d.random.choice(sources) for _ in range(width)]
                result[name] = picks[0] if width == 1 else "{" + ", ".join(picks) + "}"
        else:
            how = d.random.random()
            if how < 0.9:
                result[name] = d.state(width) if how < 0.6 else d.value(width)
    return result


def xadc(d, library, pins):
    pads = {}
    for line in pins.splitlines()[1:]:
        pin, _, site, _, function = line.split(",")
        match = re.search(r"_AD(\d+)([PN])_", function)
        if match and site.startswith("IOB") and pin not in BOARDS[d.part]["ports"].values():
            pads.setdefault(int(match[1]), {})[match[2]] = (pin, site)
    nets, used = {"P": ["1'b0"] * 16, "N": ["1'b0"] * 16}, []
    for channel, pair in sorted(pads.items()):
        if len(pair) == 2 and d.random.random() < 0.5:
            for side, (pin, site) in sorted(pair.items()):
                used.append(site)
                port = f"aux{side.lower()}{channel}"
                d.ports.append(f"input wire {port}")
                d.pins.append(f"set_property -dict {{PACKAGE_PIN {pin} IOSTANDARD LVCMOS33}} [get_ports {port}]")
                nets[side][channel] = port
    settings = {f"INIT_{index:02X}": d.value(16) for index in range(0x40, 0x60)}
    settings |= d.pick(IS_CONVSTCLK_INVERTED=["1'b0", "1'b1"], IS_DCLK_INVERTED=["1'b0", "1'b1"])
    if d.part.startswith("xc7z"):
        settings["SIM_DEVICE"] = "ZYNQ"
    fixed = {f"VAUX{side}": "{" + ", ".join(reversed(values)) + "}" for side, values in nets.items()}
    d.cell("XADC", "monitor", settings, connect(d, cell_ports(library, "XADC"), "monitor", ["clock", "slow"], (*fixed, "VP", "VN")) | fixed, {"pads": used})


def ps(d, library, pins):
    d.wire("ps_clocks", 4, observe=False)
    clocks = ["clock", "slow"]
    for index in range(4):
        if d.random.random() < 0.6:
            d.wire(f"ps_clock{index}", observe=False)
            d.body.append(f"    BUFG ps_buffer{index} (.I(ps_clocks[{index}]), .O(ps_clock{index}));")
            d.pins.append(f"create_clock -period 20 [get_pins {{processor/FCLKCLK[{index}]}}]")
            clocks.append(f"ps_clock{index}")
    d.cell("PS7", "processor", {}, connect(d, cell_ports(library, "PS7"), "ps", clocks, ("FCLKCLK",)) | {"FCLKCLK": "ps_clocks"})
    d.body[-1] = d.body[-1].replace("#() ", "")


FAMILIES = {"xadc": xadc, "ps": ps}


def write_design(folder, family, seed, library, pins):
    d = Design(f"{family}-{seed}", xc7target.PART)
    FAMILIES[family](d, library, pins)
    d.write(folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=Path)
    parser.add_argument("--library", type=Path, required=True, help="Vivado's data/verilog/src/unisim_comp.v")
    parser.add_argument("--package-pins", type=Path, required=True)
    parser.add_argument("--family", choices=FAMILIES, required=True)
    parser.add_argument("--seeds", type=int, nargs="+", required=True)
    args = parser.parse_args()
    args.run.mkdir(exist_ok=True)
    for seed in args.seeds:
        write_design(args.run / f"{args.family}-{seed}", args.family, seed, args.library, args.package_pins.read_text())


if __name__ == "__main__":
    main()
