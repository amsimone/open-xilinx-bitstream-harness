#!/usr/bin/env python3
"""Generate designs for database rows that random designs seldom reach, for random_probe.tcl and the part in XC7_PART.

Families: serial (every pad has an ISERDESE2 or OSERDESE2 with any width, an OFB loop, or registers on data and tristate),
slice (one structure per slice and tile type: carries, registered and wide multiplexers, dual tables, shift register chains),
leaf (ten clocks per region, one of them the IDELAYCTRL reference), control (only IDELAYCTRL, for sweep_leaves.tcl), memory (block RAM full of random contents), chain (DSP48E1
cascades and constant CARRYINSEL), spread (MMCME2_ADV with spread spectrum), buffer (BUFGCTRL and BUFMRCE start states),
region (every BUFHCE and BUFR of the part, with random settings and no loads),
monitor (XADC with random registers), compensation (clock managers fed from clock pads of their own or a neighbouring region, with
every COMPENSATION and feedback path) and drive (pads with every LVCMOS18 or SSTL135 strength).
"""

import argparse
import json
from pathlib import Path

from generate_hard_block_probes import BITS, BOARDS, Design
from generate_io_logic_probes import read_pads
from verify_upstream_update import database
import xc7target

ZERO, ONE = "1'b0", "1'b1"
DSP_DEFAULTS = {f"{name}REG": 1 for name in "AD ALUMODE CARRYIN CARRYINSEL C D INMODE M OPMODE P".split()} | {
    "AUTORESET_PATDET": "NO_RESET", "MASK": "48'h3fffffffffff", "PATTERN": "48'h0", "SEL_MASK": "MASK", "SEL_PATTERN": "PATTERN", "USE_PATTERN_DETECT": "NO_PATDET", "USE_SIMD": "ONE48",
    "IS_ALUMODE_INVERTED": "4'h0", "IS_CARRYIN_INVERTED": "1'b0", "IS_CLK_INVERTED": "1'b0", "IS_INMODE_INVERTED": "5'h0", "IS_OPMODE_INVERTED": "7'h0"}


def pad_cell(d, name, pad, kind, pins, standard="LVCMOS33", options=None):
    port = f"p_{name}"
    d.ports.append(f"{dict(IBUF='input', OBUF='output', IOBUF='inout')[kind]} wire {port}")
    extra = "".join(f" {k} {v}" for k, v in (options or {}).items())
    d.pins.append(f"set_property -dict {{PACKAGE_PIN {pad['pin']} IOSTANDARD {standard}{extra}}} [get_ports {port}]")
    body = {{"IBUF": "I", "OBUF": "O", "IOBUF": "IO"}[kind]: port} | pins
    d.body.append(f'    (* DONT_TOUCH = "TRUE" *) {kind} pad_{name} ({", ".join(f".{k}({v})" for k, v in body.items())});')
    strength = {} if kind == "IBUF" or standard.startswith("SSTL") else {"DRIVE": 12, "SLEW": "SLOW"}
    d.choices[f"pad_{name}"] = {"primitive": kind, "standard": standard, "site": pad["site"]} | strength | (options or {})


def serial(d, grid, pads):
    r = d.random
    for number, pad in enumerate(p for pair in pads for p in pair if p):
        n, place = str(number), lambda block: pad["site"].replace("IOB", block)
        kind = r.choice(["input", "input", "output", "output", "loop", "registers"])
        if kind == "registers":
            d.body.append(f"    wire o_{n}, t_{n};")
            style = r.choice(["FDRE", "FDSE", "FDCE", "FDPE", "LDCE", "LDPE"])
            clock, enable, reset = {"F": ("C", "CE"), "L": ("G", "GE")}[style[0]] + ({"RE": "R", "SE": "S", "CE": "CLR", "PE": "PRE"}[style[2:]],)
            inverted, line, choice = r.choice(BITS), d.state(), {"role": "inout", "output": "ff"}
            for key in "ot":
                initial = r.choice(BITS)
                d.body.append(f'    (* DONT_TOUCH = "TRUE", IOB = "TRUE" *) {style} #(.INIT({initial}), .IS_{clock}_INVERTED({inverted})) ff_{key}_{n} (.{clock}(clock), .{enable}({d.state()}), .{reset}({line}), .D({d.state()}), .Q({key}_{n}));')
                choice[key] = {"type": style, "INIT": initial, "IS_C_INVERTED": inverted}
            pad_cell(d, n, pad, "IOBUF", {"I": f"o_{n}", "T": f"t_{n}", "O": d.wire(f"i_{n}")})
            d.choices[pad["site"]] = choice
            continue
        rate = r.choice(["SDR", "SDR", "DDR"])
        width = r.choice([2, 3, 4, 5, 6, 7, 8] if rate == "SDR" else [4, 6, 8])
        inverted, reset, enable = r.choice(BITS), d.state(), d.state()
        if kind != "input":
            tq = r.choice(["BUF", "SDR"] + (["DDR"] * 4 if rate == "DDR" and width == 4 else []))
            s = {"SERDES_MODE": "MASTER", "DATA_RATE_OQ": rate, "DATA_RATE_TQ": tq, "DATA_WIDTH": width, "TRISTATE_WIDTH": 4 if tq == "DDR" else 1, "IS_CLK_INVERTED": inverted}
            s |= d.pick(INIT_OQ=BITS, INIT_TQ=BITS, SRVAL_OQ=BITS, SRVAL_TQ=BITS)
            s |= {f"IS_T{i}_INVERTED": r.choice(BITS) for i in range(1, s["TRISTATE_WIDTH"] + 1)}
            d.body.append(f"    wire o_{n}, t_{n}, fb_{n};")
            if kind == "loop":
                s |= {"DATA_RATE_TQ": "SDR", "TRISTATE_WIDTH": 1}
                s = {name: value for name, value in s.items() if not name.startswith("IS_T")}
            pins = {"CLK": "clock", "CLKDIV": "slow", "RST": reset, "OCE": enable, "TCE": ZERO if kind == "loop" else d.state(), "TBYTEIN": ZERO, "SHIFTIN1": ZERO, "SHIFTIN2": ZERO, "OQ": f"o_{n}"} | ({} if kind == "loop" else {"TQ": f"t_{n}"})
            pins |= {f"D{i}": d.state() if i <= width else ZERO for i in range(1, 9)} | {f"T{i}": d.state() if i <= s["TRISTATE_WIDTH"] and kind != "loop" else ZERO for i in range(1, 5)}
            if kind == "loop":
                pins["OFB"] = f"fb_{n}"
            d.cell("OSERDESE2", f"oserdes_{n}", s, pins, None, place("OLOGIC"))
            # An OFB loop takes the input path of the pad.
            pad_cell(d, n, pad, *(("OBUF", {"I": f"o_{n}"}) if kind == "loop" else ("IOBUF", {"I": f"o_{n}", "T": f"t_{n}", "O": d.wire(f"i_{n}")})))
        else:
            pad_cell(d, n, pad, "IBUF", {"O": d.wire(f"i_{n}", observe=False)})
        if kind == "output":
            continue
        mode = "NETWORKING" if kind == "loop" or rate == "SDR" else r.choice(["NETWORKING", "MEMORY", "MEMORY_QDR", "OVERSAMPLE"])
        if mode != "NETWORKING":
            width = 4
        s = {"SERDES_MODE": "MASTER", "DATA_RATE": rate, "DATA_WIDTH": width, "INTERFACE_TYPE": mode, "IOBDELAY": "NONE", "NUM_CE": r.choice([1, 2]), "OFB_USED": "TRUE" if kind == "loop" else "FALSE",
             "IS_CLK_INVERTED": inverted, "IS_CLKB_INVERTED": BITS[inverted == ZERO], "IS_OCLK_INVERTED": ZERO, "IS_OCLKB_INVERTED": ONE, "IS_CLKDIV_INVERTED": ZERO if mode == "OVERSAMPLE" else r.choice(BITS)}
        pins = {"CLK": "clock", "CLKB": "clock", "CLKDIV": ZERO if mode == "OVERSAMPLE" else "slow", "CLKDIVP": ZERO, "RST": reset, "CE1": enable, "CE2": d.state(), "BITSLIP": d.state() if mode == "NETWORKING" else ZERO,
                "DYNCLKSEL": ZERO, "DYNCLKDIVSEL": ZERO, "OCLK": ZERO if mode == "NETWORKING" else "clock", "OCLKB": ZERO if mode == "NETWORKING" else "clock", "DDLY": ZERO, "SHIFTIN1": ZERO, "SHIFTIN2": ZERO,
                "OFB": f"fb_{n}" if kind == "loop" else ZERO, "D": ZERO if kind == "loop" else f"i_{n}"}
        pins |= {f"Q{i}": d.wire(f"q_{n}_{i}") for i in range(1, width + 1)}
        d.cell("ISERDESE2", f"iserdes_{n}", s, pins, None, place("ILOGIC"))


def missing(site):
    """Vivado refuses these slices of the XC7A200T: the grid lists them where the transceivers are, in the bottom and top clock regions."""
    x, y = map(int, site[7:].split("Y"))
    return xc7target.PART.startswith("xc7a200t") and 52 <= x <= 113 and not 50 <= y < 200


def slices(d, grid, pads):
    r, kinds = d.random, {}
    for tile in grid.values():
        for site, kind in tile["sites"].items():
            if kind in ("SLICEL", "SLICEM") and not missing(site):
                kinds.setdefault((tile["type"], int(site[7:].split("Y")[0]) % 2, kind), []).append(site)
    number = 0
    for (tile, half, kind), sites in sorted(kinds.items()):
        shapes = ["carry"] * 12 + ["dual"] * 8 + ["wide"] * 8 + (["shift"] * 8 if kind == "SLICEM" else [])
        for site, shape in zip(r.sample(sites, min(len(shapes), len(sites))), shapes):
            n, number = f"s{number}", number + 1
            at = lambda bel: f'(* DONT_TOUCH = "TRUE", LOC = "{site}", BEL = "{bel}" *)'
            enable, reset = d.state(), d.state()
            ff = lambda bel, name, source: d.body.append(f"    {at(bel)} FDRE {n}_{name} (.C(clock), .CE({enable}), .R({reset}), .D({source}), .Q({d.wire(f'{n}_{name}_q')}));")
            if shape == "carry":
                sel, ext, out, sums = (d.wire(f"{n}_{name}", 4, observe=False) for name in ("sel", "ext", "co", "sum"))
                low = [r.random() < 0.5 for _ in range(4)]
                for i, letter in enumerate("ABCD"):
                    inputs = "".join(f", .I{k}({d.state()})" for k in range(5))
                    d.body.append(f"    {at(letter + '6LUT')} LUT6_2 #(.INIT({d.value(64)})) {n}_l{i} (.I5(1'b1){inputs}, .O6({sel}[{i}]), .O5({ext}[{i}]));" if low[i]
                                  else f"    {at(letter + '6LUT')} LUT5 #(.INIT({d.value(32)})) {n}_l{i} (.I0({d.state()}), .I1({d.state()}), .I2({d.state()}), .I3({d.state()}), .I4({d.state()}), .O({sel}[{i}]));")
                data = ", ".join(f"{ext}[{i}]" if low[i] else d.state() for i in (3, 2, 1, 0))
                start = r.choice([ZERO, ONE, d.state()]) if low[0] else r.choice([ZERO, ONE])
                d.body.append(f'    (* DONT_TOUCH = "TRUE", LOC = "{site}" *) CARRY4 {n}_c (.CI(1\'b0), .CYINIT({start}), .S({sel}), .DI({{{data}}}), .CO({out}), .O({sums}));')
                for i, letter in enumerate("ABCD"):
                    first, second = r.choice([(out, sums), (sums, out), (out, None), (None, out), (sums, None)])
                    if first:
                        ff(f"{letter}FF", f"r{i}", f"{first}[{i}]")
                    if second:
                        d.outputs.append(f"{second}[{i}]")
            elif shape == "dual":
                for i, letter in enumerate("ABCD"):
                    six, five = d.wire(f"{n}_six{i}", observe=False), d.wire(f"{n}_five{i}", observe=False)
                    d.body.append(f"    {at(letter + '6LUT')} LUT6_2 #(.INIT({d.value(64)})) {n}_l{i} (.I5(1'b1){''.join(f', .I{k}({d.state()})' for k in range(5))}, .O6({six}), .O5({five}));")
                    way = r.choice(["both", "both", "swap", "bypass"])
                    ff(f"{letter}FF", f"a{i}", five if way == "swap" else six)
                    if way != "swap":
                        ff(f"{letter}5FF", f"b{i}", five if way == "both" else d.state())
                    if way == "swap":
                        d.outputs.append(six)
                    elif way == "bypass":
                        d.outputs.append(five)
            elif shape == "wide":
                tables = []
                for i, letter in enumerate("ABCD"):
                    tables.append(d.wire(f"{n}_t{i}", observe=False))
                    d.body.append(f"    {at(letter + '6LUT')} LUT6 #(.INIT({d.value(64)})) {n}_l{i} ({', '.join(f'.I{k}({d.state()})' for k in range(6))}, .O({tables[-1]}));")
                low, high = d.wire(f"{n}_f7a", observe=False), d.wire(f"{n}_f7b", observe=False)
                d.body.append(f"    {at('F7AMUX')} MUXF7 {n}_ma (.I0({tables[1]}), .I1({tables[0]}), .S({d.state()}), .O({low}));")
                d.body.append(f"    {at('F7BMUX')} MUXF7 {n}_mb (.I0({tables[3]}), .I1({tables[2]}), .S({d.state()}), .O({high}));")
                results = [("A", low), ("C", high)]
                if r.random() < 0.5:
                    top = d.wire(f"{n}_f8", observe=False)
                    d.body.append(f"    {at('F8MUX')} MUXF8 {n}_mc (.I0({high}), .I1({low}), .S({d.state()}), .O({top}));")
                    results = [("B", top)]
                for letter, wire in results:
                    if r.random() < 0.5:
                        ff(f"{letter}FF", f"w{letter}", wire)
                    else:
                        d.outputs.append(wire)
            else:
                source, count = d.state(), r.choice([2, 3, 4, 4])
                address = ", ".join(d.state() for _ in range(5))
                for i, letter in list(enumerate("DCBA"))[4 - count:] if r.random() < 0.3 else list(enumerate("DCBA"))[:count]:
                    onward = d.wire(f"{n}_c{i}", observe=False)
                    d.cell("SRLC32E", f"{n}_l{i}", {"INIT": d.value(32)}, {"CLK": "clock", "CE": enable, "A": f"{{{address}}}", "D": source, "Q": d.wire(f"{n}_q{i}"), "Q31": onward}, {"shift_out": False})
                    d.body[-1] = d.body[-1].replace('DONT_TOUCH = "TRUE"', f'DONT_TOUCH = "TRUE", LOC = "{site}", BEL = "{letter}6LUT"')
                    last, source = f"{n}_l{i}", onward
                if letter == "A" and r.random() < 0.5:
                    d.body.append(f"    {at('DFF')} FDRE {n}_end (.C(clock), .CE({enable}), .R(1'b0), .D({onward}), .Q({d.wire(f'{n}_end_q')}));")
                elif letter == "A":
                    d.outputs.append(onward)
                    d.choices[last]["shift_out"] = True


def leaf(d, grid, pads):
    r, clocks = d.random, []
    for i in range(11):
        d.body.append(f"    reg toggle_{i} = 0; always @(posedge clock) toggle_{i} <= {d.state()}; wire many_{i}; BUFG many_buffer_{i} (.I(toggle_{i}), .O(many_{i}));")
        clocks.append(f"many_{i}")
    regions = {}
    for number, pad in enumerate(p for pair in pads for p in pair if p):
        row = int(pad["site"].rsplit("Y", 1)[1]) // 50
        regions.setdefault((pad["site"].split("Y")[0].removeprefix("IOB_X"), row), []).append((number, pad))
    for (x, row), members in regions.items():
        mine = r.sample(clocks, 11)
        d.cell("IDELAYCTRL", f"control_{x}_{row}", {}, {"REFCLK": mine[0], "RST": d.state(), "RDY": d.wire(f"ready_{x}_{row}")}, None, f"IDELAYCTRL_X{x}Y{row}")
        d.body[-1] = d.body[-1].replace(" #()", "")
        for number, pad in members:
            pad_cell(d, str(number), pad, "IBUF", {"O": d.wire(f"i_{number}", observe=False)})
            inverted = r.choice(BITS)
            d.cell("IDDR", f"iddr_{number}", {"IS_C_INVERTED": inverted, "DDR_CLK_EDGE": "SAME_EDGE"}, {"C": r.choice(mine[1:]), "CE": d.state(), "D": f"i_{number}", "R": ZERO, "S": ZERO, "Q1": d.wire(f"a_{number}"), "Q2": d.wire(f"b_{number}")}, None, pad["site"].replace("IOB", "ILOGIC"))


def control(d, grid, pads):
    """Only an IDELAYCTRL per bank, for sweep_leaves.tcl."""
    d.body.append("    wire reference; BUFG reference_buffer (.I(state[3]), .O(reference));")
    for site in sorted({f"IDELAYCTRL_{'X' + p['site'][5:].split('Y')[0]}Y{int(p['site'].rsplit('Y', 1)[1]) // 50}" for pair in pads for p in pair if p}):
        d.body.append(f'    (* DONT_TOUCH = "TRUE", LOC = "{site}" *) IDELAYCTRL {site.lower()} (.REFCLK(reference), .RST({d.state()}), .RDY({d.wire("ready_" + site.lower())}));')


def memory(d, grid, pads):
    sites = sorted(site for tile in grid.values() if tile["type"] in ("BRAM_L", "BRAM_R") for site, kind in tile["sites"].items() if kind.startswith(("RAMB18", "FIFO18")))
    right = [site for tile in grid.values() if tile["type"] == "BRAM_R" for site, kind in tile["sites"].items() if kind.startswith(("RAMB18", "FIFO18"))]
    for i, site in enumerate(d.random.sample(sorted(right), min(36, len(right))) + d.random.sample(sites, 12)):
        s = {"RAM_MODE": "TDP", "READ_WIDTH_A": 18, "WRITE_WIDTH_A": 18} | {f"INIT_{k:02X}": d.value(256) for k in range(64)} | {f"INITP_{k:02X}": d.value(256) for k in range(8)}
        site = site.replace("FIFO18", "RAMB18")
        if any(f'"{site}"' in line for line in d.body):
            continue
        d.cell("RAMB18E1", f"ram_{i}", s, {"CLKARDCLK": "clock", "CLKBWRCLK": "clock", "ADDRARDADDR": d.state(14), "ADDRBWRADDR": d.state(14), "DIADI": d.state(16), "DIBDI": "16'h0", "DIPADIP": d.state(2), "DIPBDIP": "2'h0",
                                         "WEA": d.state(2), "WEBWE": "4'h0", "ENARDEN": d.state(), "ENBWREN": ZERO, "REGCEAREGCE": ZERO, "REGCEB": ZERO, "RSTRAMARSTRAM": d.state(), "RSTRAMB": ZERO, "RSTREGARSTREG": ZERO, "RSTREGB": ZERO,
                                         "DOADO": d.wire(f"ram_{i}_o", 16)}, None, site)


def chain(d, grid, pads):
    r = d.random
    columns = {}
    for tile in grid.values():
        for site in tile["sites"]:
            if site.startswith("DSP48_"):
                x, y = map(int, site[7:].split("Y"))
                columns.setdefault(x, []).append(y)
    number = 0
    for x, rows in sorted(columns.items()):
        start = r.randrange(0, len(rows) - 6)
        previous = None
        for step in range(6):
            n = f"dsp{number}"
            number += 1
            s = {"USE_DPORT": "FALSE", "USE_MULT": "MULTIPLY", "AREG": 1, "BREG": 1, "ACASCREG": 1, "BCASCREG": 1, "A_INPUT": "DIRECT", "B_INPUT": "DIRECT"}
            for port in "AB":
                if previous and r.random() < 0.7:
                    s[f"{port}_INPUT"] = "CASCADE"
            pins = {"CLK": "clock", "A": "30'h0" if s["A_INPUT"] == "CASCADE" else d.state(30), "B": "18'h0" if s["B_INPUT"] == "CASCADE" else d.state(18), "C": d.state(48), "D": "25'h0", "OPMODE": d.state(7), "ALUMODE": d.state(4), "INMODE": d.state(5),
                    "CARRYINSEL": f"{{{r.choice([ONE, ZERO])}, {r.choice([ONE, ZERO])}, {r.choice([ONE, ZERO])}}}", "CARRYIN": d.state(), "P": d.wire(f"{n}_p", 48)}
            pins |= {"ACIN": f"{previous}_a" if previous else "30'h0", "BCIN": f"{previous}_b" if previous else "18'h0", "PCIN": "48'h0", "CARRYCASCIN": ZERO, "MULTSIGNIN": ZERO,
                     "ACOUT": d.wire(f"{n}_a", 30, observe=False), "BCOUT": d.wire(f"{n}_b", 18, observe=False)}
            pins |= {pin: d.state() for pin in "CEA1 CEA2 CEAD CEALUMODE CEB1 CEB2 CEC CECARRYIN CECTRL CED CEINMODE CEM CEP RSTA RSTALLCARRYIN RSTALUMODE RSTB RSTC RSTCTRL RSTD RSTINMODE RSTM RSTP".split()}
            d.cell("DSP48E1", n, s, pins, None, f"DSP48_X{x}Y{sorted(rows)[start + step]}")
            d.choices[n] = DSP_DEFAULTS | d.choices[n]
            previous = n
    d.pins.append("set_property SEVERITY {Warning} [get_drc_checks {DPIP-* DPOP-* DPREG-* REQP-* DSPS-*}]")


def spread(d, grid, pads):
    for i, site in enumerate(sorted(site for tile in grid.values() for site in tile["sites"] if site.startswith("MMCME2_ADV_"))):
        d.wire(f"fb_{i}", observe=False), d.wire(f"out_{i}", observe=False)
        s = {"CLKIN1_PERIOD": 20.0, "CLKFBOUT_MULT_F": float(d.random.randrange(16, 29)), "DIVCLK_DIVIDE": d.random.choice([1, 1, 2]), "BANDWIDTH": "LOW", "CLKOUT0_DIVIDE_F": 20.0, "SS_EN": d.random.choice(["TRUE", "TRUE", "TRUE", "FALSE"]),
             "SS_MODE": d.random.choice(["CENTER_HIGH", "CENTER_LOW", "DOWN_HIGH", "DOWN_LOW"]), "SS_MOD_PERIOD": d.random.randrange(4000, 40001)}
        d.cell("MMCME2_ADV", f"mmcm_{i}", s, {"CLKIN1": "clock", "CLKIN2": ZERO, "CLKINSEL": ONE, "CLKFBOUT": f"fb_{i}", "CLKFBIN": f"fb_{i}", "RST": d.state(), "PWRDWN": ZERO, "LOCKED": d.wire(f"locked_{i}"), "CLKOUT0": f"out_{i}",
                                            "DCLK": ZERO, "DEN": ZERO, "DWE": ZERO, "DADDR": "7'h0", "DI": "16'h0", "PSCLK": ZERO, "PSEN": ZERO, "PSINCDEC": ZERO}, None, site)
        d.body.append(f'    (* DONT_TOUCH = "TRUE" *) reg r_{i} = 0; always @(posedge out_{i}) r_{i} <= {d.state()};')
    d.pins.append("set_property SEVERITY {Warning} [get_drc_checks {PDRC-* AVAL-* REQP-*}]")


def buffer(d, grid, pads):
    r = d.random
    for number in range(32):
        one = r.choice(["FALSE", "TRUE"])
        d.wire(f"g_{number}", observe=False)
        d.cell("BUFGCTRL", f"global_{number}", {"INIT_OUT": r.choice([0, 1]), "PRESELECT_I0": one, "PRESELECT_I1": "FALSE" if one == "TRUE" else r.choice(["TRUE", "TRUE", "FALSE"])},
               {"I0": d.state(), "I1": d.state(), "O": f"g_{number}"} | {pin: d.state() for pin in ("S0", "S1", "CE0", "CE1", "IGNORE0", "IGNORE1")}, None, f"BUFGCTRL_X0Y{number}")
    # Two of the 32 go to the clocks of every design. They must be in the half of the device with the clock pin.
    free = (14, 15) if d.part.startswith("xc7a35t") else (30, 31)
    d.body[:] = [line for line in d.body if not any(f"global_{n} " in line or f" g_{n};" in line for n in free)]
    for n in free:
        d.choices.pop(f"global_{n}")
    inputs = [p for pair in pads for p in pair if p and "MRCC" in p["pin_function"] and "P_" in p["pin_function"]]
    for i, pad in enumerate(inputs):
        pad_cell(d, f"mr{i}", pad, "IBUF", {"O": d.wire(f"mr_{i}", observe=False)})
        d.wire(f"mo_{i}", observe=False), d.wire(f"io_{i}", observe=False)
        d.cell("BUFMRCE", f"multi_{i}", {"INIT_OUT": r.choice([0, 1]), "CE_TYPE": r.choice(["SYNC", "ASYNC"])}, {"I": f"mr_{i}", "CE": d.state(), "O": f"mo_{i}"})
        d.body.append(f'    (* DONT_TOUCH = "TRUE" *) BUFR regional_{i} (.I(mo_{i}), .CE(1\'b1), .CLR(1\'b0), .O(io_{i}));')
        d.body.append(f'    (* DONT_TOUCH = "TRUE" *) reg mload_{i} = 0; always @(posedge io_{i}) mload_{i} <= {d.state()};')


def region(d, grid, pads):
    for site in sorted(site for tile in grid.values() for site in tile["sites"]):
        name = site.lower()
        if site.startswith("BUFHCE_"):
            d.cell("BUFHCE", name, d.pick(CE_TYPE=["SYNC", "ASYNC"], INIT_OUT=[0, 1], IS_CE_INVERTED=[ZERO, ONE]), {"I": d.state(), "CE": d.state(), "O": d.wire(f"out_{name}", observe=False)}, site=site)
        elif site.startswith("BUFR_"):
            divide = d.random.choice(["BYPASS", *"12345678"])
            d.cell("BUFR", name, {"BUFR_DIVIDE": divide}, {"I": d.state(), "O": d.wire(f"out_{name}", observe=False)} | ({"CE": ONE, "CLR": ZERO} if divide == "BYPASS" else {"CE": d.state(), "CLR": d.state()}), site=site)


def monitor(d, grid, pads):
    s = {f"INIT_{number:02X}": f"16'h{d.random.getrandbits(16):04x}" for number in (0x50, 0x51, 0x52, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58, 0x5C)}
    d.cell("XADC", "monitor", s, {"DCLK": "slow", "DEN": d.state(), "DWE": d.state(), "DADDR": d.state(7), "DI": d.state(16), "RESET": d.state(), "CONVST": d.state(), "CONVSTCLK": ZERO, "VP": ZERO, "VN": ZERO, "VAUXP": "16'h0", "VAUXN": "16'h0", "DO": d.wire("answer", 16)}, {"pads": []})


def drive(d, grid, pads):
    standard = "SSTL135" if d.random.random() < 0.4 else "LVCMOS18"
    for number, pad in enumerate(p for pair in pads for p in pair if p):
        options = {"SLEW": d.random.choice(["SLOW", "FAST"])} | ({"DRIVE": d.random.choice([4, 8, 12, 16, 24])} if standard == "LVCMOS18" else {})
        pad_cell(d, str(number), pad, "OBUF", {"I": d.state()}, standard, options)
    d.level = "LVCMOS18" if standard == "LVCMOS18" else "LVCMOS135"


def compensation(d, grid, pads):
    r = d.random
    region = {site: tile["clock_region"] for tile in grid.values() if tile.get("clock_region") for site in tile["sites"]}
    clocks, others, lines = {}, [], set()
    for first, second in pads:
        if first and second and "CC_" in first["pin_function"]:
            clocks.setdefault(region[first["site"].replace("IOB", "ILOGIC")], []).append(first)
        else:
            others += [pad for pad in (first, second) if pad]
    r.shuffle(others)
    for group in clocks.values():
        r.shuffle(group)
    sites = sorted(site for site in region if site.startswith(("MMCME2_ADV_", "PLLE2_ADV_")))
    r.shuffle(sites)
    for site in sites:
        kind, place = site.rsplit("_", 1)
        name, big, home = site.lower(), kind.startswith("MMCM"), region[site]
        near = [f"{home[:3]}{int(home[3:]) + step}" for step in (-1, 1)]  # Vivado often takes another path over two regions, and then refuses the design
        mode = r.choice(["ZHOLD", "ZHOLD", "BUF_IN", "INTERNAL", "EXTERNAL"])
        path = r.choice(["pad", "pad", "pad", "backbone", "backbone", "backbone", "BUFG", "BUFH"])
        source = [pad for where in ([home] if path in ("pad", "BUFH") else near if path == "backbone" else list(clocks)) for pad in clocks.get(where, ())]
        # A pad always takes the same one of the four backbone lines, so in a column each of the four places serves one clock.
        line = lambda pad: (home[:2], int(pad["site"].rsplit("Y", 1)[1]) % 50 // 2)
        if path == "backbone":
            source = [pad for pad in source if line(pad) not in lines]
        if not source:
            path, source = "BUFG", [pad for group in clocks.values() for pad in group]
        if not source:
            continue
        def take(pad):
            for group in clocks.values():
                if pad in group:
                    group.remove(pad)
            return pad
        pad = take(r.choice(source))
        if path == "backbone":
            lines.add(line(pad))
        feedback = {"INTERNAL": "direct", "EXTERNAL": "pads"}.get(mode, r.choice(["BUFG", "BUFG", "BUFH"]))
        if feedback == "pads" and not clocks.get(home):
            mode, feedback = "BUF_IN", "BUFG"
        pad_cell(d, f"{name}_in", pad, "IBUF", {"O": d.wire(f"{name}_pad", observe=False)})
        d.wire(f"{name}_in", observe=False), d.wire(f"{name}_fo", observe=False), d.wire(f"{name}_fi", observe=False), d.wire(f"{name}_o", observe=False)
        d.body.append(f"    {path} {name}_b (.I({name}_pad), .O({name}_in));" if path.startswith("BUF") else f"    assign {name}_in = {name}_pad;")
        if feedback == "pads":
            pad_cell(d, f"{name}_fo", others.pop(next(i for i, pad in enumerate(others) if region[pad["site"].replace("IOB", "OLOGIC")] == home)), "OBUF", {"I": f"{name}_fo"})
            pad_cell(d, f"{name}_fi", take(clocks[home][0]), "IBUF", {"O": f"{name}_fi"})
        else:
            d.body.append(f"    {feedback} {name}_f (.I({name}_fo), .O({name}_fi));" if feedback != "direct" else f"    assign {name}_fi = {name}_fo;")
        if path == "backbone":
            d.pins.append(f"set_property CLOCK_DEDICATED_ROUTE BACKBONE [get_nets {{{name}_pad[0]}}]")
        second = r.random() < 0.3
        turns = r.choice([16, 18, 20, 24])
        s = {"CLKIN1_PERIOD": 20.0, "CLKIN2_PERIOD": 20.0, "COMPENSATION": mode, "BANDWIDTH": r.choice(["OPTIMIZED", "HIGH", "LOW"]), "CLKFBOUT_MULT_F" if big else "CLKFBOUT_MULT": float(turns) if big else turns,
             "CLKOUT0_DIVIDE_F" if big else "CLKOUT0_DIVIDE": float(turns) if big else turns}
        pins = {"CLKIN1": ZERO if second else f"{name}_in", "CLKIN2": f"{name}_in" if second else ZERO, "CLKINSEL": BITS[not second], "RST": d.state(), "PWRDWN": ZERO, "CLKFBOUT": f"{name}_fo", "CLKFBIN": f"{name}_fi",
                "LOCKED": d.wire(f"{name}_locked"), "DCLK": ZERO, "DEN": ZERO, "DWE": d.state(), "DADDR": "7'h0", "DI": "16'h0", "CLKOUT0": f"{name}_o"}
        d.cell(kind, name, s, pins, site=site)
        d.body.append(f'    (* DONT_TOUCH = "TRUE" *) reg {name}_r = 0; always @(posedge {name}_o) {name}_r <= {d.state()};')
        d.outputs.append(f"{name}_r")
        d.choices[site] = {"role": "clock manager", "DWE": "fabric", "COMPENSATION": mode, "input": path, "feedback": feedback, "clkin2": second}


FAMILIES = {"serial": serial, "slice": slices, "leaf": leaf, "control": control, "memory": memory, "chain": chain, "spread": spread, "buffer": buffer, "region": region, "monitor": monitor, "drive": drive, "compensation": compensation}


def write_design(folder, family, seed, grid, package_pins):
    d = Design(f"reach-{family}-{seed}", xc7target.PART)
    FAMILIES[family](d, grid, read_pads(package_pins.splitlines(), set(BOARDS[d.part]["ports"].values())))
    d.write(folder)
    level = getattr(d, "level", None)
    if level:
        pins = folder / "pins.xdc"
        pins.write_text(pins.read_text().replace("IOSTANDARD LVCMOS33", f"IOSTANDARD {'SSTL135' if level == 'LVCMOS135' else level}"))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=Path)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--families", nargs="+", default=list(FAMILIES))
    parser.add_argument("--seeds", type=int, nargs="+", required=True)
    args = parser.parse_args()
    family = xc7target.family()
    grid = json.loads(database(args.repository, args.revision, f"{xc7target.fabric(args.openxc7)}/tilegrid.json", family))
    pins = database(args.repository, args.revision, f"{xc7target.PART}/package_pins.csv", family)
    args.run.mkdir(exist_ok=True)
    for name in args.families:
        for seed in args.seeds:
            write_design(args.run / f"{name}-{seed}", name, seed, grid, pins)


if __name__ == "__main__":
    main()
