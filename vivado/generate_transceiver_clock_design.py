#!/usr/bin/env python3
"""Generate one design per transceiver quad with every clock that leaves the quad on a BUFG, as the start for route_transceiver_clocks.tcl.

Vivado 2026.2 writes the clock routes that leave a quad only if a clock also enters it. DRPCLK of the four channels, DRPCLK of
the common block alone, and the user clocks of the channels each had this effect. Other clock pins were not tried. Without such a
clock all of these bits stay 0 and no message says so. That is why every channel has a DRPCLK here, and why force_routes.tcl, which
unroutes the design first, does not work for these routes.
"""

import argparse
from pathlib import Path

import generate_transceiver_probes as probes
from generate_hard_block_probes import Design


def generate(folder, seed):
    probes.select(seed)
    d = Design(f"transceiver-clocks-{seed}", probes.PART)
    clocks, references = [], {}
    for i, (p, n) in enumerate(probes.REFERENCES):
        d.ports += [f"input wire ref{i}_p", f"input wire ref{i}_n"]
        d.pins += [f"set_property PACKAGE_PIN {p} [get_ports ref{i}_p]", f"set_property PACKAGE_PIN {n} [get_ports ref{i}_n]", f"create_clock -period 10 [get_ports ref{i}_p]"]
        d.wire(f"ref{i}", observe=False), d.wire(f"half{i}", observe=False)
        d.cell("IBUFDS_GTE2", f"reference{i}", {}, {"I": f"ref{i}_p", "IB": f"ref{i}_n", "CEB": "1'b0", "O": f"ref{i}", "ODIV2": f"half{i}"}, site=f"IBUFDS_GTE2_X{probes.COLUMN}Y{probes.BUFFER + i}")
        references[f"GTREFCLK{i}"] = f"ref{i}"
        clocks.append(f"half{i}")
    nets = {"PLL0OUTCLK": "pll0", "PLL0OUTREFCLK": "pll0ref", "PLL1OUTCLK": "pll1", "PLL1OUTREFCLK": "pll1ref"}
    for net in nets.values():
        d.wire(net, observe=False)
    d.cell("GTPE2_COMMON", "common", {}, nets | references, site=f"GTPE2_COMMON_X{probes.COLUMN}Y{probes.COMMON}")
    for channel, (rx_p, rx_n, tx_p, tx_n) in enumerate(probes.CHANNELS):
        for port, pin, way in (("rx", rx_p, "input"), ("rx_n", rx_n, "input"), ("tx", tx_p, "output"), ("tx_n", tx_n, "output")):
            d.ports.append(f"{way} wire {port}{channel}")
            d.pins.append(f"set_property PACKAGE_PIN {pin} [get_ports {port}{channel}]")
        d.wire(f"outTX{channel}", observe=False), d.wire(f"outRX{channel}", observe=False)
        clocks += [f"outTX{channel}", f"outRX{channel}"]
        d.cell("GTPE2_CHANNEL", f"channel{channel}", {}, {"GTPRXP": f"rx{channel}", "GTPRXN": f"rx_n{channel}", "GTPTXP": f"tx{channel}", "GTPTXN": f"tx_n{channel}", "TXOUTCLK": f"outTX{channel}", "RXOUTCLK": f"outRX{channel}", "DRPCLK": "clock",
               "PLL0CLK": "pll0", "PLL0REFCLK": "pll0ref", "PLL1CLK": "pll1", "PLL1REFCLK": "pll1ref"}, site=f"GTPE2_CHANNEL_X{probes.COLUMN}Y{probes.CHANNEL + channel}")
    for net in clocks:
        d.wire(f"{net}_buffered", observe=False)
        d.body.append(f'    (* DONT_TOUCH = "TRUE" *) BUFG {net}_buffer (.I({net}), .O({net}_buffered));')
        d.body.append(f'    (* DONT_TOUCH = "TRUE" *) reg {net}_load = 0; always @(posedge {net}_buffered) {net}_load <= {d.state()};')
    d.write(folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=Path)
    parser.add_argument("--seeds", type=int, nargs="+", default=[0], help="the quad, 0 to 2, on the largest XC7A200T package")
    args = parser.parse_args()
    args.run.mkdir()
    for seed in args.seeds:
        generate(args.run / f"clocks-{seed}", seed)


if __name__ == "__main__":
    main()
