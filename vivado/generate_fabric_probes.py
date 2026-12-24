#!/usr/bin/env python3
"""Generate random designs with the ordinary parts of the fabric, for random_probe.tcl and the part in XC7_PART.

differential: two true differential output standards in every bank that may have them.
pads: every I/O standard of high range banks with random drive, slew, pulls, terminations and directions, one supply voltage per bank.
logic: look-up tables, distributed RAM, shift registers, carry chains, wide multiplexers, every register type, and DSP48E1 blocks.
timing: MMCM and PLL counters, regional, multi-region and global clock buffers with their dividers and controls.
config: the configuration blocks.
"""

import re

from generate_hard_block_probes import BOARDS, Design
from generate_io_logic_probes import read_pads
import xc7target

# Single-ended standards by bank supply: name, drive strengths (None if fixed), whether inputs compare with VREF, and split termination.
STANDARDS = {
    "3.3": [("LVCMOS33", (4, 8, 12, 16), False), ("LVTTL", (4, 8, 12, 16, 24), False), ("PCI33_3", None, False)],
    "2.5": [("LVCMOS25", (4, 8, 12, 16), False)],
    "1.8": [("LVCMOS18", (4, 8, 12, 16, 24), False), ("HSTL_I_18", None, True), ("HSTL_II_18", None, True), ("SSTL18_I", None, True), ("SSTL18_II", None, True), ("MOBILE_DDR", None, False)],
    "1.5": [("LVCMOS15", (4, 8, 12, 16), False), ("HSTL_I", None, True), ("HSTL_II", None, True), ("SSTL15", None, True), ("SSTL15_R", None, True)],
    "1.35": [("SSTL135", None, True), ("SSTL135_R", None, True)],
    "1.2": [("LVCMOS12", (4, 8, 12), False), ("HSUL_12", None, True)]}
VREF = {"1.8": "0.9", "1.5": "0.75", "1.35": "0.675", "1.2": "0.6"}
PAIRS = {"3.3": ["TMDS_33"], "2.5": ["LVDS_25", "RSDS_25", "MINI_LVDS_25", "PPDS_25", "BLVDS_25"],
         "1.8": ["DIFF_HSTL_I_18", "DIFF_HSTL_II_18", "DIFF_SSTL18_I", "DIFF_SSTL18_II", "DIFF_MOBILE_DDR"], "1.5": ["DIFF_HSTL_I", "DIFF_HSTL_II", "DIFF_SSTL15", "DIFF_SSTL15_R"],
         "1.35": ["DIFF_SSTL135", "DIFF_SSTL135_R"], "1.2": ["DIFF_HSUL_12"]}
LOGIC_LEVEL = {"3.3": "LVCMOS33", "2.5": "LVCMOS25", "1.8": "LVCMOS18", "1.5": "LVCMOS15", "1.35": "SSTL135", "1.2": "LVCMOS12"}


def differential(d, package_pins):
    """All banks at 2.5 V with two true differential output standards, which need both bias generators of a bank."""
    return pads(d, package_pins, "2.5")


def bias(d, package_pins):
    """All banks at 1.5 V, mostly differential, for the receiver bias of SSTL pairs."""
    return pads(d, package_pins, "1.5")


def pads(d, package_pins, only=None):
    """Returns the I/O standards of the three board ports, which share the banks."""
    r = d.random
    rows = {line.split(",")[0]: line.split(",") for line in package_pins.splitlines()[1:]}
    board = BOARDS[d.part]["ports"]
    supply, allowed = {}, {}  # a bank takes at most two true differential output standards
    for port, pin in board.items():
        bank = rows[pin][1]
        # Bank 14 of the Artix part configures the device, at the 3.3 V that CONFIG_VOLTAGE names.
        supply.setdefault(bank, "3.3" if d.part.startswith("xc7a") and bank == "14" else only or r.choice([v for v in STANDARDS if v != "1.35"]))
    count = 0
    for p, n in read_pads(package_pins.splitlines(), set(board.values())):
        volts = supply.setdefault(p["bank"], "3.3" if d.part.startswith("xc7a") and p["bank"] in ("14", "15") else only or r.choice(list(STANDARDS)))
        if r.random() < 0.15:
            continue
        paired = n and r.random() < (0.9 if only else 0.35)
        for pad in [p] if paired else filter(None, (p, n)):
            count += 1
            name, options = f"io{count}", {}
            way = r.choice(["in", "out", "tri", "both"])
            if paired:
                standard = r.choice(allowed.setdefault(p["bank"], r.sample(PAIRS[volts][:4] if only else PAIRS[volts], min(2 if volts == "2.5" else 9, len(PAIRS[volts])))))
                true_pair = standard in ("TMDS_33", "LVDS_25", "RSDS_25", "MINI_LVDS_25", "PPDS_25")
                way = r.choice(["in", "out"]) if true_pair else "tri" if way == "both" and re.search(r"HSTL_I(_18)?$|SSTL18_I$", standard) else way
                if not true_pair and way != "in":
                    options["SLEW"] = r.choice(["FAST", "SLOW"]) if standard != "BLVDS_25" else "SLOW"
                if standard in ("LVDS_25", "RSDS_25", "MINI_LVDS_25", "PPDS_25") and way == "in":
                    options["DIFF_TERM"] = r.choice(["TRUE", "FALSE"])
            else:
                standard, drives, vref = r.choice(STANDARDS[volts])
                if way == "both" and standard in ("HSTL_I", "HSTL_I_18", "SSTL18_I"):
                    way = "tri"
                if way != "in":
                    if drives:
                        options["DRIVE"] = r.choice(drives)
                    if standard not in ("PCI33_3",):
                        options["SLEW"] = r.choice(["FAST", "SLOW"])
            if paired and "SSTL" in standard and way in ("in", "both") and r.random() < 0.4:
                options["DQS_BIAS"] = "TRUE"
            elif ("SSTL" in standard or "HSTL" in standard) and way in ("in", "both") and r.random() < 0.5:
                options["IN_TERM"] = r.choice(["UNTUNED_SPLIT_40", "UNTUNED_SPLIT_50", "UNTUNED_SPLIT_60"])
            elif way != "out" and not (paired and way == "in" and options.get("DIFF_TERM") == "TRUE"):
                options["PULLTYPE"] = r.choice(["PULLUP", "PULLDOWN", "KEEPER", "NONE", "NONE"])
            if way in ("in", "both") and standard not in ("PCI33_3", "MOBILE_DDR", "DIFF_MOBILE_DDR", "TMDS_33", "BLVDS_25") and (paired or vref):
                options["IBUF_LOW_PWR"] = r.choice(["TRUE", "FALSE"])
            direction = {"in": "input", "both": "inout"}.get(way, "output")
            ports = [name, f"{name}_n"] if paired else [name]
            d.ports += [f"{direction} wire {port}" for port in ports]
            for port, row in zip(ports, (p, n) if paired else (pad,)):
                d.pins.append(f"set_property PACKAGE_PIN {row['pin']} [get_ports {port}]")
                d.pins.append(f"set_property IOSTANDARD {standard} [get_ports {port}]")
                for option, value in options.items():
                    if option == "PULLTYPE":
                        if value != "NONE":
                            d.pins.append(f"set_property PULLTYPE {value} [get_ports {port}]")
                    else:
                        d.pins.append(f"set_property {option} {value} [get_ports {port}]")
            kind = {"in": "IBUF", "out": "OBUF", "tri": "OBUFT", "both": "IOBUF"}[way] + ("DS" if paired else "")
            outer = ({"in": {"I": name, "IB": f"{name}_n"}, "both": {"IO": name, "IOB": f"{name}_n"}}.get(way, {"O": name, "OB": f"{name}_n"}) if paired
                     else {"in": {"I": name}, "both": {"IO": name}}.get(way, {"O": name}))
            inner = ({"O": d.wire(f"from_{name}")} if way in ("in", "both") else {}) | ({"I": d.state()} if way != "in" else {}) | ({"T": d.state()} if way in ("tri", "both") else {})
            d.body.append(f"    (* DONT_TOUCH = \"TRUE\" *) {kind} buffer_{name} ({', '.join(f'.{k}({v})' for k, v in (outer | inner).items())});")
            d.choices[f"buffer_{name}"] = {"primitive": kind, "standard": standard, "site": pad["site"]} | options
    for bank, volts in supply.items():
        if volts in VREF:
            d.pins.append(f"set_property INTERNAL_VREF {VREF[volts]} [get_iobanks {bank}]")
    return {port: LOGIC_LEVEL[supply[rows[pin][1]]] for port, pin in board.items()}


def dsp(d, name):
    r, s = d.random, {}
    multiply = r.choice(["MULTIPLY", "DYNAMIC", "NONE"])
    s["USE_MULT"], s["USE_SIMD"] = multiply, r.choice(["ONE48", "TWO24", "FOUR12"]) if multiply == "NONE" else "ONE48"
    s["USE_DPORT"] = r.choice(["TRUE", "FALSE"]) if multiply != "NONE" else "FALSE"
    for port in "AB":
        s[f"{port}REG"] = r.choice([0, 1, 2])
        s[f"{port}CASCREG"] = r.choice([1, 2]) if s[f"{port}REG"] == 2 else s[f"{port}REG"]
    for register in ("CREG", "DREG", "ADREG", "PREG", "ALUMODEREG", "CARRYINREG", "CARRYINSELREG", "INMODEREG", "OPMODEREG"):
        s[register] = r.choice([0, 1])
    s["MREG"] = r.choice([0, 1]) if multiply != "NONE" else 0
    s["USE_PATTERN_DETECT"] = r.choice(["NO_PATDET", "PATDET"])
    s["SEL_MASK"], s["SEL_PATTERN"] = r.choice(["MASK", "C", "ROUNDING_MODE1", "ROUNDING_MODE2"]), r.choice(["PATTERN", "C"])
    s["AUTORESET_PATDET"] = r.choice(["NO_RESET", "RESET_MATCH", "RESET_NOT_MATCH"]) if s["PREG"] and s["USE_PATTERN_DETECT"] == "PATDET" else "NO_RESET"
    s["MASK"], s["PATTERN"] = d.value(48), d.value(48)
    s |= {"IS_ALUMODE_INVERTED": d.value(4), "IS_OPMODE_INVERTED": d.value(7), "IS_INMODE_INVERTED": d.value(5), "IS_CARRYIN_INVERTED": d.value(1), "IS_CLK_INVERTED": d.value(1)}
    pins = {"A": d.state(30), "B": d.state(18), "C": d.state(48), "D": d.state(25), "CLK": r.choice(["clock", "slow"]), "CARRYIN": d.state(), "CARRYINSEL": "3'b000",
            "ALUMODE": d.state(4), "INMODE": d.state(5), "OPMODE": d.state(7)}
    pins |= {pin: d.state() if r.random() < 0.7 else "1'b1" for pin in "CEA1 CEA2 CEAD CEALUMODE CEB1 CEB2 CEC CECARRYIN CECTRL CED CEINMODE CEM CEP".split()}
    pins |= {pin: d.state() if r.random() < 0.5 else "1'b0" for pin in "RSTA RSTALLCARRYIN RSTALUMODE RSTB RSTC RSTCTRL RSTD RSTINMODE RSTM RSTP".split()}
    pins |= {"P": d.wire(f"{name}_p", 48), "CARRYOUT": d.wire(f"{name}_carry", 4)}
    if s["USE_PATTERN_DETECT"] == "PATDET":
        pins |= {"PATTERNDETECT": d.wire(f"{name}_match"), "OVERFLOW": d.wire(f"{name}_over")}
    d.cell("DSP48E1", name, s, pins)


def logic(d, package_pins):
    r, one = d.random, lambda: d.random.choice(["1'b0", "1'b1"])
    for i in range(10):
        dsp(d, f"dsp{i}")
    clock = lambda: r.choice(["clock", "slow"])
    for i in range(60):
        kind = r.choice(["FDRE", "FDSE", "FDCE", "FDPE", "LDCE", "LDPE"])
        reset = {"FDRE": "R", "FDSE": "S", "FDCE": "CLR", "FDPE": "PRE", "LDCE": "CLR", "LDPE": "PRE"}[kind]
        latch = kind.startswith("LD")
        d.cell(kind, f"register{i}", {"INIT": one(), "IS_G_INVERTED" if latch else "IS_C_INVERTED": one()},
               ({"G": clock(), "GE": d.state()} if latch else {"C": clock(), "CE": r.choice([d.state(), "1'b1"])}) | {reset: r.choice([d.state(), "1'b0"]), "D": d.state(), "Q": d.wire(f"register{i}_q")})
    for i in range(20):
        kind = r.choice(["SRL16E", "SRLC32E"])
        width = 16 if kind == "SRL16E" else 32
        q = {"Q": d.wire(f"shift{i}_q")} | ({"Q31": d.wire(f"shift{i}_end")} if width == 32 and r.random() < 0.6 else {})
        address = {f"A{n}": d.state() for n in range(4)} if width == 16 else {"A": d.state(5)}
        d.cell(kind, f"shift{i}", {"INIT": d.value(width), "IS_CLK_INVERTED": one()}, {"CLK": clock(), "CE": d.state(), "D": d.state()} | address | q, {"shift_out": "Q31" in q})
    for i in range(16):
        kind = r.choice(["RAM32M", "RAM64M", "RAM128X1D", "RAM256X1S", "RAM64X1D", "RAM32X1S", "RAM32X1D", "RAM128X1S", "RAM64X1S"])
        s, pins = {"IS_WCLK_INVERTED": one()}, {"WCLK": clock(), "WE": d.state()}
        if kind.endswith("M"):
            bits, wide = (5, 2) if kind == "RAM32M" else (6, 1)
            for port in "ABCD":
                s[f"INIT_{port}"] = d.value(64)
                pins |= {f"ADDR{port}": d.state(bits), f"DI{port}": d.state(wide), f"DO{port}": d.wire(f"memory{i}_{port.lower()}", wide)}
        else:
            depth, dual = int(re.match(r"RAM(\d+)", kind)[1]), kind.endswith("D")
            bits = depth.bit_length() - 1
            s["INIT"] = d.value(depth)
            pins["D"] = d.state()
            wide = depth >= 128 and kind != "RAM128X1S"
            pins |= {"A": d.state(bits)} if wide else {f"A{n}": d.state() for n in range(bits)}
            if dual:
                pins |= ({"DPRA": d.state(bits)} if wide else {f"DPRA{n}": d.state() for n in range(bits)}) | {"SPO": d.wire(f"memory{i}_s"), "DPO": d.wire(f"memory{i}_d")}
            else:
                pins["O"] = d.wire(f"memory{i}_o")
        d.cell(kind, f"memory{i}", s, pins)
    for i in range(12):
        links = ["1'b0"] + [d.wire(f"carry{i}_{n}", 4, observe=False) for n in range(3)]
        for n in range(3):
            first = {"CYINIT": r.choice(["1'b0", "1'b1", d.state()]), "CI": "1'b0"} if not n else {"CI": f"{links[n]}[3]", "CYINIT": "1'b0"}
            d.cell("CARRY4", f"chain{i}_{n}", {}, first | {"DI": d.state(4), "S": d.state(4), "O": d.wire(f"sum{i}_{n}", 4), "CO": links[n + 1]})
            d.body[-1] = d.body[-1].replace("#() ", "")
    for i in range(24):
        for half in "ab":
            d.wire(f"wide{i}{half}", observe=False)
            for quarter in "01":
                d.wire(f"table{i}{half}{quarter}", observe=False)
                d.cell("LUT6", f"lut{i}{half}{quarter}", {"INIT": d.value(64)}, {f"I{n}": d.state() for n in range(6)} | {"O": f"table{i}{half}{quarter}"})
            d.cell("MUXF7", f"seven{i}{half}", {}, {"I0": f"table{i}{half}0", "I1": f"table{i}{half}1", "S": d.state(), "O": f"wide{i}{half}"})
            d.body[-1] = d.body[-1].replace("#() ", "")
        d.cell("MUXF8", f"eight{i}", {}, {"I0": f"wide{i}a", "I1": f"wide{i}b", "S": d.state(), "O": d.wire(f"eight{i}_o")})
        d.body[-1] = d.body[-1].replace("#() ", "")
    for i in range(20):
        d.cell("LUT6_2", f"double{i}", {"INIT": d.value(64)}, {f"I{n}": d.state() for n in range(6)} | {"O6": d.wire(f"double{i}_6"), "O5": d.wire(f"double{i}_5")})


def timing(d, package_pins):
    r, board = d.random, BOARDS[d.part]
    made = []
    for x, rows in enumerate(board["columns"]):
        for y in range(rows):
            for kind in ("MMCME2_ADV", "PLLE2_ADV"):
                if r.random() < 0.35:
                    continue
                name, big = f"{kind[:4].lower()}_{x}_{y}", kind.startswith("MMCM")
                divide = r.choice([1, 1, 2])
                turns = (r.randrange(96 * divide, 192 * divide) / 8 if r.random() < 0.6 else float(r.randrange(12 * divide, 24 * divide))) if big else r.randrange(16 * divide, 32 * divide)
                s = {"CLKIN1_PERIOD": 20.0, "CLKIN2_PERIOD": 20.0, "DIVCLK_DIVIDE": divide, "BANDWIDTH": r.choice(["OPTIMIZED", "HIGH", "LOW"]), "STARTUP_WAIT": r.choice(["TRUE", "FALSE"]),
                     "CLKFBOUT_MULT_F" if big else "CLKFBOUT_MULT": turns if big else int(turns)}
                fine = big and r.random() < 0.3
                share = r.randrange(56)  # one static fine phase for the whole block
                for n in range(7 if big else 6):
                    fraction = big and n == 0 and r.random() < 0.6
                    value = r.randrange(16, 200) / 8 if fraction else r.choice([1, 2, 3, 4, 5, 7, 8, 12, 16, 25, 60, 64, 65, 100, 128])
                    s[f"CLKOUT{n}_DIVIDE" + ("_F" if big and n == 0 else "")] = float(value) if big and n == 0 else value
                    if not fraction and value > 1 and value <= 64:
                        s[f"CLKOUT{n}_DUTY_CYCLE"] = round(r.randrange(1, 2 * value) / (2 * value), 3)
                        s[f"CLKOUT{n}_PHASE"] = round(45.0 / value * r.randrange(0, 8 * value), 3)
                    if fine and not fraction and not (big and isinstance(turns, float) and turns % 1):
                        s[f"CLKOUT{n}_USE_FINE_PS"] = r.choice(["TRUE", "FALSE"])
                        if s[f"CLKOUT{n}_USE_FINE_PS"] == "TRUE":
                            s[f"CLKOUT{n}_PHASE"] = round((share + 56 * r.randrange(min(value, 60))) * 360 / 56 / value, 4)
                            s.pop(f"CLKOUT{n}_DUTY_CYCLE", None)
                s |= {f"IS_{pin}_INVERTED": r.choice(["1'b0", "1'b1"]) for pin in ("RST", "PWRDWN", "CLKINSEL") + (("PSEN", "PSINCDEC") if big else ())}
                d.wire(f"{name}_fb", observe=False)
                pins = {"CLKIN1": "clock", "CLKIN2": "slow", "CLKINSEL": d.state(), "RST": d.state(), "PWRDWN": d.state(), "CLKFBOUT": f"{name}_fb", "CLKFBIN": f"{name}_fb", "LOCKED": d.wire(f"{name}_locked"),
                        "DCLK": "slow", "DEN": d.state(), "DWE": d.state(), "DADDR": d.state(7), "DI": d.state(16), "DO": d.wire(f"{name}_do", 16)}
                if big:
                    pins |= {"PSCLK": "slow", "PSEN": d.state(), "PSINCDEC": d.state(), "PSDONE": d.wire(f"{name}_psdone")}
                for n in range(7 if big else 6):
                    if r.random() < 0.7:
                        pins[f"CLKOUT{n}"] = d.wire(f"{name}_{n}", observe=False)
                        made.append((f"{name}_{n}", x, y, n))
                d.cell(kind, name, s, pins, site=f"{kind}_X{x}Y{y}")
                d.choices[f"{kind}_X{x}Y{y}"] = {"role": "clock manager", "DWE": "fabric"}
    r.shuffle(made)
    # Each buffered clock drives a toggle that the result observes.
    used = 0
    for net, x, y, n in made[:14]:
        out = d.wire(f"buffered{used}", observe=False)
        kind = r.choice(["BUFG", "BUFGCTRL", "BUFHCE", "BUFGCE"])
        if kind == "BUFG":
            d.body.append(f"    BUFG buffer{used} (.I({net}), .O({out}));")
        elif kind == "BUFGCE":
            d.cell("BUFGCTRL", f"buffer{used}", {"INIT_OUT": r.choice([0, 1]), "PRESELECT_I0": "FALSE", "PRESELECT_I1": "FALSE", "IS_CE0_INVERTED": r.choice(["1'b0", "1'b1"])},
                   {"I0": net, "I1": net, "S0": "1'b1", "S1": "1'b0", "CE0": d.state(), "CE1": "1'b0", "IGNORE0": "1'b0", "IGNORE1": "1'b1", "O": out})
        elif kind == "BUFGCTRL":
            other = next((m[0] for m in made if m[1:3] == (x, y) and m[0] != net), net)
            s = {"INIT_OUT": r.choice([0, 1]), "PRESELECT_I0": r.choice(["TRUE", "FALSE"])}
            s["PRESELECT_I1"] = "FALSE" if s["PRESELECT_I0"] == "TRUE" else r.choice(["TRUE", "FALSE"])
            s |= {f"IS_{pin}_INVERTED": r.choice(["1'b0", "1'b1"]) for pin in ("CE0", "CE1", "S0", "S1", "IGNORE0", "IGNORE1")}
            d.cell("BUFGCTRL", f"buffer{used}", s, {"I0": net, "I1": other, "O": out} | {pin: d.state() for pin in ("S0", "S1", "CE0", "CE1", "IGNORE0", "IGNORE1")})
        else:
            d.cell("BUFHCE", f"buffer{used}", {"CE_TYPE": r.choice(["SYNC", "ASYNC"]), "INIT_OUT": r.choice([0, 1]), "IS_CE_INVERTED": r.choice(["1'b0", "1'b1"])}, {"I": net, "CE": d.state(), "O": out})
        d.body.append(f"    (* DONT_TOUCH = \"TRUE\" *) reg toggle{used} = 0; always @(posedge {out}) toggle{used} <= ~toggle{used};")
        d.outputs.append(f"toggle{used}")
        used += 1
    # Regional buffers need a clock capable pad in their own region.
    seen = set()
    for line in package_pins.splitlines()[1:]:
        pin, bank, site, _, function = line.split(",")
        place = re.fullmatch(r"IOB_X(\d+)Y(\d+)", site)
        if not place or not re.search(r"P_T\d(_AD\d+P)?_MRCC", function) or pin in board["ports"].values():
            continue
        x, region = int(place[1]), int(place[2]) // 50
        if (x, region) in seen or r.random() < 0.15:
            continue
        seen.add((x, region))
        name = f"regional{x}_{region}"
        d.ports.append(f"input wire {name}_pad")
        d.pins += [f"set_property -dict {{PACKAGE_PIN {pin} IOSTANDARD LVCMOS33}} [get_ports {name}_pad]", f"create_clock -period 20 [get_ports {name}_pad]"]
        d.body.append(f"    wire {name}_in; IBUF {name}_ibuf (.I({name}_pad), .O({name}_in));")
        source = f"{name}_in"
        if r.random() < 0.5:
            d.wire(f"{name}_multi", observe=False)
            d.cell("BUFMRCE", f"{name}_mr", {"CE_TYPE": r.choice(["SYNC", "ASYNC"]), "INIT_OUT": r.choice([0, 1]), "IS_CE_INVERTED": r.choice(["1'b0", "1'b1"])}, {"I": source, "CE": d.state(), "O": f"{name}_multi"})
            source = f"{name}_multi"
        out = d.wire(f"{name}_clock", observe=False)
        divide = r.choice(["BYPASS", "1", "2", "3", "4", "5", "6", "7", "8"])
        d.cell("BUFR", f"{name}_r", {"BUFR_DIVIDE": divide}, {"I": source, "O": out} | ({"CE": d.state(), "CLR": d.state()} if divide != "BYPASS" else {"CE": "1'b1", "CLR": "1'b0"}))
        d.body.append(f"    (* DONT_TOUCH = \"TRUE\" *) reg {name}_t = 0; always @(posedge {out}) {name}_t <= ~{name}_t;")
        d.outputs.append(f"{name}_t")


def config(d, package_pins):
    r = d.random
    for chain in (1, 2, 3, 4):
        if r.random() < 0.6:
            outs = {pin: d.wire(f"scan{chain}_{pin.lower()}") for pin in ("CAPTURE", "DRCK", "RESET", "RUNTEST", "SEL", "SHIFT", "TCK", "TDI", "TMS", "UPDATE") if r.random() < 0.7}
            d.cell("BSCANE2", f"scan{chain}", {"JTAG_CHAIN": chain, "DISABLE_JTAG": "FALSE"}, outs | {"TDO": d.state()})
    if r.random() < 0.6:
        d.cell("CAPTUREE2", "capture", {"ONESHOT": r.choice(["TRUE", "FALSE"])}, {"CAP": d.state(), "CLK": "clock"})
    if r.random() < 0.6:
        d.cell("DNA_PORT", "identity", {"SIM_DNA_VALUE": "57'h0"}, {"DOUT": d.wire("identity_out"), "CLK": "clock", "DIN": d.state(), "READ": d.state(), "SHIFT": d.state()})
    if r.random() < 0.6:
        d.cell("EFUSE_USR", "fuses", {"SIM_EFUSE_VALUE": "32'h0"}, {"EFUSEUSR": d.wire("fuse_values", 32)})
    if r.random() < 0.6:
        d.cell("FRAME_ECCE2", "frame_check", {"FARSRC": r.choice(["EFAR", "FAR"]), "FRAME_RBT_IN_FILENAME": "NONE"},
               {"CRCERROR": d.wire("ecc_crc"), "ECCERROR": d.wire("ecc_error"), "FAR": d.wire("ecc_far", 26), "SYNDROME": d.wire("ecc_syndrome", 13), "SYNBIT": d.wire("ecc_bit", 5), "SYNWORD": d.wire("ecc_word", 7)})
    if r.random() < 0.7:
        d.cell("ICAPE2", "access", {"ICAP_WIDTH": r.choice(["X8", "X16", "X32"]), "DEVICE_ID": "32'h3651093", "SIM_CFG_FILE_NAME": "NONE"},
               {"O": d.wire("access_o", 32), "CLK": "clock", "CSIB": d.state(), "I": d.state(32), "RDWRB": d.state()}, site=r.choice(["ICAP_X0Y0", "ICAP_X0Y1"]))
    if r.random() < 0.6:
        d.cell("USR_ACCESSE2", "user_access", {}, {"CFGCLK": d.wire("user_clock"), "DATA": d.wire("user_data", 32), "DATAVALID": d.wire("user_valid")})
        d.body[-1] = d.body[-1].replace("#() ", "")


FAMILIES = {"pads": pads, "differential": differential, "bias": bias, "logic": logic, "timing": timing, "config": config}


def write_design(folder, family, seed, package_pins):
    d = Design(f"{family}-{seed}", xc7target.PART)
    levels = FAMILIES[family](d, package_pins)
    d.write(folder)
    if levels:
        text = (folder / "pins.xdc").read_text()
        for port, standard in levels.items():
            text = text.replace(f"IOSTANDARD LVCMOS33}} [get_ports {port}]", f"IOSTANDARD {standard}}} [get_ports {port}]")
        (folder / "pins.xdc").write_text(text)


def main():
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=Path)
    parser.add_argument("--package-pins", type=Path, required=True)
    parser.add_argument("--family", choices=FAMILIES, required=True)
    parser.add_argument("--seeds", type=int, nargs="+", required=True)
    args = parser.parse_args()
    args.run.mkdir(exist_ok=True)
    for seed in args.seeds:
        write_design(args.run / f"{args.family}-{seed}", args.family, seed, args.package_pins.read_text())


if __name__ == "__main__":
    main()
