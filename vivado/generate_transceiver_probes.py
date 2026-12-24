#!/usr/bin/env python3
"""Generate random designs of an Artix-7 part (XC7_PART) with the GTP transceivers and the PCIe block, for random_probe.tcl.

Every parameter gets a random legal value (ranges from Vivado's own simulation models), every input a register, a constant or
nothing, and the clocks come from fabric, from the reference clock buffers and from the transceivers themselves.
choices.json maps each cell to its settings.
"""

import argparse
import json
from pathlib import Path
import re

from generate_hard_block_probes import Design
import xc7target

PART = xc7target.PART

# Vivado accepts fewer values than its simulation models list.
DIVIDERS = [1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20]
ACCEPTED = {"PLL0_FBDIV": DIVIDERS, "PLL0_REFCLK_DIV": DIVIDERS, "PLL1_FBDIV": DIVIDERS, "PLL1_REFCLK_DIV": DIVIDERS, "RXOUT_DIV": [1, 2, 4, 8, 16], "TXOUT_DIV": [1, 2, 4, 8, 16],
            "RX_DATA_WIDTH": [16, 20, 32, 40], "TX_DATA_WIDTH": [16, 20, 32, 40]}
FIXED = {"PLL0OUTCLK", "PLL0OUTREFCLK", "PLL1OUTCLK", "PLL1OUTREFCLK", "GTPTXN", "GTPTXP", "GTPRXN", "GTPRXP", "TXOUTCLK", "RXOUTCLK", "REFCLKOUTMONITOR0", "REFCLKOUTMONITOR1"}
CLOCK = re.compile(r"(DRPCLK|USRCLK2?|LOCKDETCLK|MONITORCLK|VALIDCLK|TSTCLK|CLKRSVD\d|PIPECLK|USERCLK2?|USERCLKPREBUF)$")
# Receive and transmit pins of each channel, the reference clock pins, and the numbers of the first channel, common block and clock buffer.
QUADS = {"xc7a35tcpg236-1": ([("B4", "A4", "D2", "D1"), ("B6", "A6", "B2", "A2")], [("B8", "A8"), ("B10", "A10")], (0, 0, 0)),
         "xc7a200tfbg484-2": ([("B8", "A8", "B4", "A4"), ("D11", "C11", "D5", "C5"), ("B10", "A10", "B6", "A6"), ("D9", "C9", "D7", "C7")], [("F6", "E6"), ("F10", "E10")], (4, 1, 2))}
# The larger package connects every quad. Quads 113, 116 and 213 are the ones that the other package leaves out, and the seed selects one.
LARGE = [([("AJ17", "AK17", "AN17", "AP17"), ("AL16", "AM16", "AN15", "AP15"), ("AJ15", "AK15", "AL14", "AM14"), ("AJ13", "AK13", "AN13", "AP13")], [("AG14", "AH14"), ("AG16", "AH16")], (0, 0, 0), 1),
         ([("F13", "E13", "B13", "A13"), ("F15", "E15", "D14", "C14"), ("D16", "C16", "B15", "A15"), ("F17", "E17", "B17", "A17")], [("H16", "G16"), ("H14", "G14")], (4, 1, 2), 1),
         ([("AL18", "AM18", "AN19", "AP19"), ("AJ19", "AK19", "AN21", "AP21"), ("AL20", "AM20", "AL22", "AM22"), ("AJ21", "AK21", "AN23", "AP23")], [("AG20", "AH20"), ("AG18", "AH18")], (0, 0, 0), 0)]
COLUMN = 0
CHANNELS, REFERENCES, (CHANNEL, COMMON, BUFFER) = QUADS.get(PART, ([], [], (0, 0, 0)))


def select(seed):
    global CHANNELS, REFERENCES, CHANNEL, COMMON, BUFFER, COLUMN
    if PART.startswith("xc7a200tffg1156"):
        CHANNELS, REFERENCES, (CHANNEL, COMMON, BUFFER), COLUMN = LARGE[seed % 3]


def interface(unisims, primitive):
    """Ports {name: (direction, width)}, default parameters and the legal values Vivado's model lists."""
    text = (unisims / f"{primitive}.v").read_text()
    ports, defaults, legal = {}, {}, {}
    for direction, width, name in re.findall(r"^\s*(input|output)\s*(?:\[(\d+):0\])?\s*(\w+)\s*[;,]?\s*$", text, re.M):
        ports[name] = (direction, int(width or 0) + 1)
    for width, name, value in re.findall(r"^\s*parameter\s*(?:integer|real)?\s*(?:\[(\d+):0\])?\s*(\w+)\s*=\s*([^;,\n]+)", text, re.M):
        if not name.startswith(("SIM_", "LOC", "XON", "MSGON")):
            defaults[name] = (int(width) + 1 if width else 0, value.strip())
    for name, values in re.findall(r"The Attribute (\w+) on .*?Legal values for this attribute are (.*?)\.\"", text):
        low = re.fullmatch(r"\s*(-?\d+)\s*to\s*(-?\d+)\s*", values)
        legal[name] = list(range(int(low[1]), int(low[2]) + 1)) if low else [int(v) if re.fullmatch(r"-?\d+", v) else v for v in re.split(r",\s*(?:or\s+)?|\s+or\s+", values.strip())]
    return ports, defaults, legal | {name: values for name, values in ACCEPTED.items() if name in legal}


def settings(d, unisims, primitive, rate=1.0):
    result, (_, defaults, legal) = {}, interface(unisims, primitive)
    for name, (width, value) in defaults.items():
        if width:
            result[name] = d.value(width) if d.random.random() < rate else re.sub(r"\s", "", value)
        elif name in legal:
            result[name] = d.random.choice(legal[name]) if d.random.random() < rate else (value.strip('"') if '"' in value else int(value))
        else:
            raise ValueError(f"{primitive}.{name}: no legal values known")
    return result


def pins(d, unisims, primitive, prefix, clocks, fixed):
    """Random connections; outputs are observed through registers."""
    result = dict(fixed)
    for name, (direction, width) in interface(unisims, primitive)[0].items():
        if name in fixed or name in FIXED:
            continue
        if direction == "output":
            if d.random.random() < 0.6:
                result[name] = d.wire(f"{prefix}_{name}", width)
        elif CLOCK.search(name):
            if d.random.random() < 0.8:
                result[name] = d.random.choice(clocks)
        elif not name.startswith(("GTREFCLK", "GTGREFCLK", "GTEAST", "GTWEST", "PLL0CLK", "PLL1CLK", "PLL0REFCLK", "PLL1REFCLK")) or name.endswith("SEL"):
            how = d.random.random()
            result[name] = d.state(width) if how < 0.65 else d.value(width) if how < 0.9 else ""
    return result


def place(d, unisims, primitive, name, values, pins, site):
    """Add a block. choices.json also records whether the fabric drives the reconfiguration write enable, and the clock pins without a net."""
    write = pins.get("DRPWE", "")
    clocks = [pin for pin in interface(unisims, primitive)[0] if CLOCK.search(pin) and not pins.get(pin)]
    d.cell(primitive, name, values, pins, {"DRPWE": "fabric" if write and "'" not in write else "tied", "unconnected": clocks}, site)


def transceivers(d, unisims, rate):
    r, clocks = d.random, ["clock", "slow"]
    references, swing = [], d.value(2)  # one setting for both buffers
    for i, (p, n) in enumerate(REFERENCES):
        if r.random() < 0.75 or (i and not references):
            d.ports += [f"input wire ref{i}_p", f"input wire ref{i}_n"]
            d.pins += [f"set_property PACKAGE_PIN {p} [get_ports ref{i}_p]", f"set_property PACKAGE_PIN {n} [get_ports ref{i}_n]", f"create_clock -period 10 [get_ports ref{i}_p]"]
            use = r.choice(["O", "O", "both", "ODIV2"]) if references else r.choice(["O", "both"])
            d.wire(f"ref{i}", observe=False), d.wire(f"half{i}", observe=False)
            d.cell("IBUFDS_GTE2", f"reference{i}", {"CLKCM_CFG": r.choice(["TRUE", "FALSE"]), "CLKRCV_TRST": r.choice(["TRUE", "FALSE"]), "CLKSWING_CFG": swing},
                   {"I": f"ref{i}_p", "IB": f"ref{i}_n", "CEB": r.choice(["1'b0", d.state()])} | ({"O": f"ref{i}"} if use != "ODIV2" else {}) | ({"ODIV2": f"half{i}"} if use != "O" else {}), site=f"IBUFDS_GTE2_X{COLUMN}Y{BUFFER + i}")
            if use != "ODIV2":
                references.append(i)
            if use != "O":
                d.wire(f"half_buffered{i}", observe=False)
                d.body.append(f"    BUFG half_buffer{i} (.I(half{i}), .O(half_buffered{i}));")
                clocks.append(f"half_buffered{i}")
    every = list(range(len(CHANNELS)))
    channels = r.choice([[0], [1], every, every, every])
    for channel in channels:
        for way in ("TX", "RX"):
            d.wire(f"out{way}{channel}", observe=False)
            if r.random() < 0.6:
                d.wire(f"back{way}{channel}", observe=False)
                d.body.append(f"    {r.choice(['BUFG', 'BUFG', 'BUFH'])} back_buffer{way}{channel} (.I(out{way}{channel}), .O(back{way}{channel}));")
                d.pins.append(f"create_clock -period 10 [get_pins channel{channel}/{way}OUTCLK]")
                if f"BUFG back_buffer{way}{channel}" in d.body[-1]:
                    clocks.append(f"back{way}{channel}")
    for net in ("pll0", "pll0ref", "pll1", "pll1ref"):
        d.wire(net, observe=False)
    fixed = {"PLL0OUTCLK": "pll0", "PLL0OUTREFCLK": "pll0ref", "PLL1OUTCLK": "pll1", "PLL1OUTREFCLK": "pll1ref"}
    fixed |= {f"GTREFCLK{i}": f"ref{i}" for i in references}
    if r.random() < 0.3:
        fixed |= {f"GTGREFCLK{i}": r.choice(["clock", "slow"]) for i in (0, 1) if r.random() < 0.7}
        d.pins.append("set_property SEVERITY {Warning} [get_drc_checks REQP-49]")  # these test inputs are refused otherwise
    place(d, unisims, "GTPE2_COMMON", "common", settings(d, unisims, "GTPE2_COMMON", rate), pins(d, unisims, "GTPE2_COMMON", "common", clocks, fixed), f"GTPE2_COMMON_X{COLUMN}Y{COMMON}")
    for channel in channels:
        rx_p, rx_n, tx_p, tx_n = CHANNELS[channel]
        for port, pin, way in (("rx", rx_p, "input"), ("rx_n", rx_n, "input"), ("tx", tx_p, "output"), ("tx_n", tx_n, "output")):
            d.ports.append(f"{way} wire {port}{channel}")
            d.pins.append(f"set_property PACKAGE_PIN {pin} [get_ports {port}{channel}]")
        user = {}
        for way in ("TX", "RX"):  # both user clock pins have to come from the same type of buffer
            if r.random() < 0.8:
                user |= {f"{way}USRCLK": r.choice(clocks), f"{way}USRCLK2": r.choice(clocks)}
            else:
                user |= {f"{way}USRCLK": "", f"{way}USRCLK2": ""}
        fixed = user | {"GTPRXP": f"rx{channel}", "GTPRXN": f"rx_n{channel}", "GTPTXP": f"tx{channel}", "GTPTXN": f"tx_n{channel}", "TXOUTCLK": f"outTX{channel}", "RXOUTCLK": f"outRX{channel}",
                 "PLL0CLK": "pll0", "PLL0REFCLK": "pll0ref", "PLL1CLK": "pll1", "PLL1REFCLK": "pll1ref"}
        place(d, unisims, "GTPE2_CHANNEL", f"channel{channel}", settings(d, unisims, "GTPE2_CHANNEL", rate), pins(d, unisims, "GTPE2_CHANNEL", f"channel{channel}", clocks, fixed), f"GTPE2_CHANNEL_X{COLUMN}Y{CHANNEL + channel}")


def pcie(d, unisims, rate):
    place(d, unisims, "PCIE_2_1", "pcie", settings(d, unisims, "PCIE_2_1", rate), pins(d, unisims, "PCIE_2_1", "pcie", ["clock", "slow"], {}), "PCIE_X0Y0")


def ports(d, unisims, seed):
    """All blocks at their defaults: the lowest four seed bits choose the reference clocks, and every reconfiguration port pin is a register, a constant or absent."""
    r = d.random
    def drp(primitive):
        result = {"DRPCLK": "clock"} if r.random() < 0.7 else {}
        for name, (way, width) in interface(unisims, primitive)[0].items():
            if name in ("DRPEN", "DRPWE", "DRPDI", "DRPADDR") and r.random() < 0.6:
                result[name] = d.state(width) if r.random() < 0.6 else f"{width}'h{r.choice([0, 1])}"
        return result
    clocks = {}
    for i, (p, n) in enumerate(REFERENCES):
        if seed >> i & 1:
            d.ports += [f"input wire ref{i}_p", f"input wire ref{i}_n"]
            d.pins += [f"set_property PACKAGE_PIN {p} [get_ports ref{i}_p]", f"set_property PACKAGE_PIN {n} [get_ports ref{i}_n]", f"create_clock -period 10 [get_ports ref{i}_p]"]
            d.wire(f"ref{i}", observe=False)
            d.cell("IBUFDS_GTE2", f"reference{i}", {}, {"I": f"ref{i}_p", "IB": f"ref{i}_n", "CEB": "1'b0", "O": f"ref{i}"}, site=f"IBUFDS_GTE2_X{COLUMN}Y{BUFFER + i}")
            clocks[f"GTREFCLK{i}"] = f"ref{i}"
        if seed >> (i + 2) & 1:
            clocks[f"GTGREFCLK{i}"] = "slow"
    d.pins.append("set_property SEVERITY {Warning} [get_drc_checks REQP-49]")
    nets = {"PLL0OUTCLK": "pll0", "PLL0OUTREFCLK": "pll0ref", "PLL1OUTCLK": "pll1", "PLL1OUTREFCLK": "pll1ref"}
    for net in nets.values():
        d.wire(net, observe=False)
    place(d, unisims, "GTPE2_COMMON", "common", {}, nets | clocks | drp("GTPE2_COMMON"), f"GTPE2_COMMON_X{COLUMN}Y{COMMON}")
    for channel, (rx_p, rx_n, tx_p, tx_n) in enumerate(CHANNELS):
        for port, pin, way in (("rx", rx_p, "input"), ("rx_n", rx_n, "input"), ("tx", tx_p, "output"), ("tx_n", tx_n, "output")):
            d.ports.append(f"{way} wire {port}{channel}")
            d.pins.append(f"set_property PACKAGE_PIN {pin} [get_ports {port}{channel}]")
        place(d, unisims, "GTPE2_CHANNEL", f"channel{channel}", {}, {"GTPRXP": f"rx{channel}", "GTPRXN": f"rx_n{channel}", "GTPTXP": f"tx{channel}", "GTPTXN": f"tx_n{channel}", "PLL0CLK": "pll0", "PLL0REFCLK": "pll0ref",
               "PLL1CLK": "pll1", "PLL1REFCLK": "pll1ref"} | drp("GTPE2_CHANNEL"), f"GTPE2_CHANNEL_X{COLUMN}Y{CHANNEL + channel}")
    place(d, unisims, "PCIE_2_1", "pcie", {}, drp("PCIE_2_1"), "PCIE_X0Y0")
    d.body = [line.replace("#() ", "") for line in d.body]


FAMILIES = {"gtp": transceivers, "pcie": pcie, "ports": ports}


def write_design(folder, family, seed, unisims):
    d = Design(f"{family}-{seed}", PART)
    select(seed)
    FAMILIES[family](d, unisims, seed if family == "ports" else 1.0 if (seed // 3 if PART.startswith("xc7a200tffg1156") else seed) % 3 else 0.15)  # every third random design stays near the defaults
    d.write(folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=Path)
    parser.add_argument("--unisims", type=Path, required=True, help="Vivado's data/verilog/src/unisims")
    parser.add_argument("--family", choices=FAMILIES, required=True)
    parser.add_argument("--seeds", type=int, nargs="+", required=True)
    args = parser.parse_args()
    args.run.mkdir(exist_ok=True)
    for seed in args.seeds:
        write_design(args.run / f"{args.family}-{seed}", args.family, seed, args.unisims)


if __name__ == "__main__":
    main()
