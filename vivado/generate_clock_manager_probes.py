#!/usr/bin/env python3
"""Generate designs with clock managers over their whole range, for random_probe.tcl and the part in XC7_PART.

Every MMCME2_ADV and PLLE2_ADV is in use, with any multiplier, divider, duty cycle, phase and bandwidth. Most of the clock rates
are out of range, so the checks of them are lowered and no board is to load these designs. check_clock_counters.py compares
the registers. The global buffers get random start values.
"""

import argparse
import json
from pathlib import Path

from generate_hard_block_probes import BITS, Design
from verify_upstream_update import database
import xc7target


def generate(folder, seed, grid):
    d = Design(f"clock-manager-{seed}", xc7target.PART)
    r = d.random
    sites = sorted(site for tile in grid.values() for site in tile["sites"] if site.startswith(("MMCME2_ADV_", "PLLE2_ADV_")))
    # A region routes 12 clocks, and the two clocks of the design are among them.
    outputs = {}
    for site in sites:
        place = site.rsplit("_", 1)[1]
        outputs.setdefault(place, []).extend((site, n) for n in range(7 if site.startswith("MMCM") else 6))
    used = {output for region in outputs.values() for output in r.sample(region, 9)}
    for site in sites:
        kind = site.rsplit("_", 1)[0]
        name, big = site.lower(), kind.startswith("MMCM")
        turns = r.randrange(16, 513) / 8 if big and r.random() < 0.6 else float(r.randrange(2, 65))
        turns = max(turns, 2.0)
        lone = site.rsplit("_", 1)[1].startswith("X0")  # columns with few blocks get the rare values more often
        if r.random() < (0.3 if lone else 0.05):
            turns = 64.0
        s = {"CLKIN1_PERIOD": 20.0, "DIVCLK_DIVIDE": r.randrange(1, 107 if big else 57), "BANDWIDTH": r.choice(["OPTIMIZED", "HIGH", "LOW"]), "STARTUP_WAIT": r.choice(["TRUE", "FALSE"]),
             "CLKFBOUT_MULT_F" if big else "CLKFBOUT_MULT": turns if big else int(turns)}
        if r.random() < (0.8 if lone else 0.5):
            s["CLKFBOUT_PHASE"] = round(45.0 / turns * r.randrange(1, min(int(8 * turns), 504)), 3)
        d.wire(f"{name}_fb", observe=False)
        inverted = r.random() < 0.3
        s["IS_CLKINSEL_INVERTED"] = BITS[inverted]
        dynamic = r.random() < 0.7
        write = d.state() if dynamic else "1'b0"
        pins = {"CLKIN1": "clock", "CLKIN2": "1'b0", "CLKINSEL": BITS[not inverted], "RST": d.state(), "PWRDWN": d.state(), "CLKFBOUT": f"{name}_fb", "CLKFBIN": f"{name}_fb" if r.random() < 0.8 else d.state(), "LOCKED": d.wire(f"{name}_locked"),
                "DCLK": "slow", "DEN": d.state() if dynamic else "1'b0", "DWE": write, "DADDR": d.state(7), "DI": d.state(16), "DO": d.wire(f"{name}_do", 16)}
        shifting = big and r.random() < 0.4
        share = r.randrange(56)  # one static fine phase for the whole block
        cascade = big and r.random() < 0.2
        if shifting:
            pins |= {"PSCLK": "slow", "PSEN": d.state(), "PSINCDEC": d.state(), "PSDONE": d.wire(f"{name}_psdone")}
            if not turns % 1 and r.random() < 0.3:
                s |= {"CLKFBOUT_USE_FINE_PS": "TRUE", "CLKFBOUT_PHASE": round((share + 56 * r.randrange(int(min(turns, 60)))) * 360 / 56 / turns, 4)}
        if cascade:
            s["CLKOUT4_CASCADE"] = "TRUE"
        for n in range(7 if big else 6):
            eighths = big and n == 0 and r.random() < 0.7
            value = r.randrange(16, 1024) / 8 if eighths else r.randrange(1, 129)
            s[f"CLKOUT{n}_DIVIDE" + ("_F" if big and n == 0 else "")] = float(value) if big and n == 0 else value
            if 1 < value <= 64 and not eighths:
                s[f"CLKOUT{n}_DUTY_CYCLE"] = round(r.randrange(1, 2 * value) / (2 * value), 3)
            # The delay counter holds 63 periods, and fractional phases share a register between outputs.
            if not (eighths and value % 1) or r.random() < 0.5:
                s[f"CLKOUT{n}_PHASE"] = round(45.0 / value * r.randrange(0, min(8 * int(value), 504)), 3)
            if shifting and not eighths and r.random() < 0.3:
                s |= {f"CLKOUT{n}_USE_FINE_PS": "TRUE", f"CLKOUT{n}_PHASE": round((share + 56 * r.randrange(int(min(value, 60)))) * 360 / 56 / value, 4)}
                s.pop(f"CLKOUT{n}_DUTY_CYCLE", None)
            if (site, n) not in used or cascade and n == 6:
                continue
            pins[f"CLKOUT{n}"] = d.wire(f"{name}_{n}", observe=False)
            d.body.append(f"    (* DONT_TOUCH = \"TRUE\" *) reg {name}_{n}_r = 0; always @(posedge {name}_{n}) {name}_{n}_r <= {d.state()};")
        d.cell(kind, name, s, pins, site=site)
        d.choices[site] = {"role": "clock manager", "DWE": "fabric" if dynamic else "tied low"}
    for number in range(32):
        if number % 16 > 1 and r.random() < 0.9:
            one = r.choice(["FALSE", "TRUE"])
            d.wire(f"buffer_{number}", observe=False)
            d.cell("BUFGCTRL", f"global_{number}", {"INIT_OUT": r.choice([0, 1]), "PRESELECT_I0": one, "PRESELECT_I1": r.choice(["FALSE", "TRUE"]) if one == "FALSE" else "FALSE"},
                   {"I0": d.state(), "I1": d.state(), "O": f"buffer_{number}"} | {pin: d.state() for pin in ("S0", "S1", "CE0", "CE1", "IGNORE0", "IGNORE1")}, site=f"BUFGCTRL_X0Y{number}")
    d.pins.append("set_property SEVERITY {Warning} [get_drc_checks {PDRC-* AVAL-* REQP-*}]")
    d.write(folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=Path)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--seeds", type=int, nargs="+", required=True)
    args = parser.parse_args()
    grid = json.loads(database(args.repository, args.revision, f"{xc7target.fabric(args.openxc7)}/tilegrid.json", xc7target.family()))
    args.run.mkdir(exist_ok=True)
    for seed in args.seeds:
        generate(args.run / f"manager-{seed}", seed, grid)


if __name__ == "__main__":
    main()
