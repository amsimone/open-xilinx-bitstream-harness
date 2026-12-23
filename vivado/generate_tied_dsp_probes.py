#!/usr/bin/env python3
"""Generate DSP48E1 designs whose control pins are tied to random constants bit by bit, for random_probe.tcl and the part in XC7_PART.

Vivado picks how to make each constant, which changes attribute positions. The modes need not make sense, so the design rule
checks about them are lowered, and no board is to load these designs.
"""

import argparse
from pathlib import Path
import re

from generate_fabric_probes import dsp
from generate_hard_block_probes import Design
import xc7target

BITS = ("1'b0", "1'b1")
MODES = {"OPMODE": 7, "ALUMODE": 4, "INMODE": 5, "CARRYIN": 1}
CONTROLS = "CEAD CEALUMODE CEC CECARRYIN CECTRL CED CEINMODE CEM CEP RSTA RSTALLCARRYIN RSTALUMODE RSTB RSTC RSTCTRL RSTD RSTINMODE RSTM RSTP".split()


def generate(folder, seed):
    d = Design(f"tied-dsp-{seed}", xc7target.PART)
    r = d.random
    for i in range(40):
        name = f"dsp{i}"
        dsp(d, name)
        line = next(n for n, text in enumerate(d.body) if f" {name} (" in text)
        attributes, pins = d.body[line].split(f" {name} (", 1)
        for pin in CONTROLS:
            if r.random() < 0.5:
                pins = re.sub(rf"\.{pin}\([^()]*\)", f".{pin}({r.choice(BITS)})", pins)
        tied = d.choices[name]["tied"] = {}
        for pin, width in MODES.items():
            bits = [r.choice(BITS) if r.random() < 0.6 else d.state() for _ in range(width)]
            pins = re.sub(rf"\.{pin}\((\{{[^()]*\}}|[^()]*)\)", f".{pin}({{{', '.join(reversed(bits))}}})", pins)
            tied[pin] = [{"1'b0": 0, "1'b1": 1}.get(bit) for bit in bits]
        d.body[line] = f"{attributes} {name} ({pins}"
    d.pins.append("set_property SEVERITY {Warning} [get_drc_checks {DPREG-* DPIP-* DPOP-* DSPS-* REQP-* PDCN-*}]")
    d.write(folder)





def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=Path)
    parser.add_argument("--seeds", type=int, nargs="+", required=True)
    args = parser.parse_args()
    args.run.mkdir(exist_ok=True)
    for seed in args.seeds:
        generate(args.run / f"tied-{seed}", seed)


if __name__ == "__main__":
    main()
