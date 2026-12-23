#!/usr/bin/env python3
"""Generate random I/O logic designs for account_set_positions.py (probe.v and pins.xdc for primitive_probe.tcl).

Every pin or differential pair gets a random role and random legal settings. choices.json maps each pin's site to them,
so that a position no database row explains can be traced to the settings that share it.
"""

import argparse
import csv
import json
from pathlib import Path
import random
import re

RESERVED = {"W5", "V17", "U16"}
KEEP = '(* DONT_TOUCH = "TRUE" *)'


class Design:
    def __init__(self, seed):
        self.random, self.body, self.taps, self.outputs, self.ports, self.pins, self.bit = random.Random(f"io-logic-{seed}"), [], 0, [], [], [], 0

    def state(self):
        self.bit += 1
        return f"state[{self.bit % 96}]"

    def pick(self, **options):
        return {key: self.random.choice(values) for key, values in options.items()}

    def cell(self, kind, name, settings, pins, site=None):
        text = lambda v: f'"{v}"' if isinstance(v, str) and "'" not in v else str(v)
        parameters = ", ".join(f".{k}({text(v)})" for k, v in settings.items())
        keep = KEEP.replace(" *)", f', LOC = "{site}" *)') if site else KEEP
        self.body.append(f"    {keep} {kind} #({parameters}) {name} ({', '.join(f'.{k}({v})' for k, v in pins.items())});")

    def out(self, name, width=1):
        self.body.append(f"    wire [{width - 1}:0] {name};")
        self.outputs.append(name)
        return name


BITS = ["1'b0", "1'b1"]
# Register types a pin can hold, with their clock, enable, and set or reset pins.
REGISTERS = {"FDRE": ("C", "CE", "R"), "FDSE": ("C", "CE", "S"), "FDCE": ("C", "CE", "CLR"), "FDPE": ("C", "CE", "PRE"),
             "LDCE": ("G", "GE", "CLR"), "LDPE": ("G", "GE", "PRE")}


def register(d, name, kind, clock, reset, inverted, source, target):
    """A flip-flop or latch that Vivado must place in the pin."""
    pins, initial = REGISTERS[kind], d.random.choice(BITS)
    d.body.append(f'    (* DONT_TOUCH = "TRUE", IOB = "TRUE" *) {kind} #(.INIT({initial}), .IS_{pins[0]}_INVERTED({inverted})) {name} '
                  f"(.{pins[0]}({clock}), .{pins[1]}({d.state()}), .{pins[2]}({reset}), .D({source}), .Q({target}));")
    return {"type": kind, "INIT": initial, "IS_C_INVERTED": inverted}


def input_side(d, n, pad, clocks, site):
    """An input path from the wire pad, or from the fabric when pad is None: optional IDELAYE2, then nothing, a flip-flop, IDDR or ISERDESE2."""
    choice, delayed = {}, pad is None or d.random.random() < 0.5
    source = pad
    if delayed:
        s = d.pick(IDELAY_TYPE=["FIXED", "VARIABLE", "VAR_LOAD", "VAR_LOAD_PIPE"], IDELAY_VALUE=list(range(32)), HIGH_PERFORMANCE_MODE=["TRUE", "FALSE"],
                   SIGNAL_PATTERN=["DATA", "CLOCK"], CINVCTRL_SEL=["TRUE", "FALSE"], IS_C_INVERTED=BITS, IS_IDATAIN_INVERTED=BITS)
        s["DELAY_SRC"] = "IDATAIN" if pad else "DATAIN"
        s["PIPE_SEL"] = "TRUE" if s["IDELAY_TYPE"] == "VAR_LOAD_PIPE" else "FALSE"
        if s["IDELAY_TYPE"] == "FIXED":
            s["CINVCTRL_SEL"], s["IS_C_INVERTED"] = "FALSE", "1'b0"
        if s["DELAY_SRC"] == "DATAIN":
            s["IS_IDATAIN_INVERTED"] = "1'b0"
        moving = s["IDELAY_TYPE"] != "FIXED"
        d.body.append(f"    wire delayed_{n};")
        pins = {"DATAOUT": f"delayed_{n}", "IDATAIN": pad or "1'b0", "DATAIN": "1'b0" if pad else d.state(),
                "C": "clock" if moving else "1'b0"}
        for pin in ("CE", "INC", "LD", "REGRST"):
            pins[pin] = d.state() if moving else "1'b0"
        pins["CINVCTRL"] = d.state() if s["CINVCTRL_SEL"] == "TRUE" else "1'b0"
        pins["LDPIPEEN"] = d.state() if s["PIPE_SEL"] == "TRUE" else "1'b0"
        pins["CNTVALUEIN"] = "{" + ", ".join(d.state() for _ in range(5)) + "}" if moving else "5'b0"
        if moving:
            pins["CNTVALUEOUT"] = d.out(f"count_{n}", 5)
        # A delay fed from the fabric could otherwise move to another pin.
        d.cell("IDELAYE2", f"delay_{n}", s, pins, site.replace("IOB", "IDELAY"))
        choice["IDELAYE2"] = s
        source = f"delayed_{n}"
    kind = d.random.choice(["none", "ff", "IDDR", "IDDR_2CLK", "ISERDESE2", "ISERDESE2", "ISERDESE2"])
    choice["input"] = kind
    if kind == "none":
        d.outputs.append(source)
    elif kind == "ff":
        choice["register"] = register(d, f"in_ff_{n}", d.random.choice(list(REGISTERS)), "clock", d.state(), d.random.choice(BITS), source, d.out(f"q_{n}"))
        if not delayed:
            choice["IOBDELAY"] = d.random.choice([None, "NONE", "IBUF", "IFD", "BOTH"])
    elif kind.startswith("IDDR"):
        s = d.pick(DDR_CLK_EDGE=["OPPOSITE_EDGE", "SAME_EDGE", "SAME_EDGE_PIPELINED"], INIT_Q1=BITS, INIT_Q2=BITS, SRTYPE=["SYNC", "ASYNC"], IS_C_INVERTED=BITS, IS_D_INVERTED=BITS)
        reset = d.random.choice(["R", "S", None])
        pins = {"C": "clock", "CE": d.state(), "D": source, "R": "1'b0", "S": "1'b0", "Q1": d.out(f"q1_{n}"), "Q2": d.out(f"q2_{n}")}
        if kind == "IDDR_2CLK":
            pins["CB"], s["IS_CB_INVERTED"] = "slow", d.random.choice(BITS)
        if reset:
            pins[reset] = d.state()
        d.cell(kind, f"iddr_{n}", s, pins)
        choice["register"] = s | {"reset": reset}
    else:
        interface = d.random.choice(["NETWORKING"] * 4 + ["MEMORY", "OVERSAMPLE"])
        rate = d.random.choice(["SDR", "DDR"]) if interface == "NETWORKING" else "DDR"
        width = d.random.choice([2, 3, 4, 5, 6, 7, 8] if rate == "SDR" else [4, 6, 8]) if interface == "NETWORKING" else 4
        s = {"INTERFACE_TYPE": interface, "DATA_RATE": rate, "DATA_WIDTH": width, "SERDES_MODE": "MASTER",
             "IOBDELAY": (d.random.choice(["BOTH", "IFD", "IBUF"]) if pad else "BOTH") if delayed else "NONE"}
        s |= d.pick(NUM_CE=[1, 2], IS_CLK_INVERTED=BITS, IS_CLKB_INVERTED=BITS, IS_D_INVERTED=BITS, IS_OCLK_INVERTED=BITS, IS_OCLKB_INVERTED=BITS,
                    DYN_CLK_INV_EN=["FALSE", "FALSE", "TRUE"], DYN_CLKDIV_INV_EN=["FALSE", "FALSE", "TRUE"],
                    **{f"{kind}_Q{i}": BITS for kind in ("INIT", "SRVAL") for i in range(1, 5)})
        # Vivado requires CLKB to be the inverse of CLK.
        s["IS_CLKB_INVERTED"] = BITS[s["IS_CLK_INVERTED"] == BITS[0]]
        s["IS_OCLKB_INVERTED"] = BITS[s["IS_OCLK_INVERTED"] == BITS[0]]
        fast, slow = d.random.choice(clocks)
        pins = {"CLK": fast, "CLKB": fast, "CLKDIV": "1'b0" if interface == "OVERSAMPLE" else slow, "CLKDIVP": "1'b0", "RST": d.state(), "CE1": d.state(),
                "CE2": d.state(), "BITSLIP": d.state() if interface == "NETWORKING" else "1'b0", "DYNCLKSEL": d.state() if s["DYN_CLK_INV_EN"] == "TRUE" else "1'b0",
                "DYNCLKDIVSEL": d.state() if s["DYN_CLKDIV_INV_EN"] == "TRUE" else "1'b0", "OCLK": "1'b0" if interface == "NETWORKING" else fast,
                "OCLKB": "1'b0" if interface == "NETWORKING" else fast, "OFB": "1'b0", "SHIFTIN1": "1'b0", "SHIFTIN2": "1'b0",
                "D": "1'b0" if delayed and s["IOBDELAY"] == "BOTH" else pad, "DDLY": source if delayed else "1'b0"}
        for i in range(1, width + 1):
            pins[f"Q{i}"] = d.out(f"q{i}_{n}")
        if d.random.random() < 0.3:
            pins["O"] = d.out(f"o_{n}")
        d.cell("ISERDESE2", f"iserdes_{n}", s, pins)
        choice["register"] = s | {"O": "O" in pins, "CLK": fast}
    return choice


def output_side(d, n, tristate, clocks):
    """Drive wire o_n, and t_n when tristate, from the fabric, a flip-flop, ODDR or OSERDESE2."""
    kind = d.random.choice(["none", "ff", "ODDR", "ODDR", "OSERDESE2", "OSERDESE2", "OSERDESE2"])
    choice = {"output": kind}
    names = [f"o_pad_{n}"] + ([f"t_pad_{n}"] if tristate else [])
    d.body.append(f"    wire {', '.join(names)};")
    if kind == "OSERDESE2":
        rate = d.random.choice(["SDR", "DDR"])
        width = d.random.choice([2, 3, 4, 5, 6, 7, 8] if rate == "SDR" else [4, 6, 8])
        tq = d.random.choice(["BUF", "SDR"] + (["DDR", "DDR"] if rate == "DDR" and width == 4 else []))
        s = {"DATA_RATE_OQ": rate, "DATA_RATE_TQ": tq, "DATA_WIDTH": width, "TRISTATE_WIDTH": 4 if tq == "DDR" else 1, "SERDES_MODE": "MASTER"}
        s |= d.pick(INIT_OQ=BITS, INIT_TQ=BITS, SRVAL_OQ=BITS, SRVAL_TQ=BITS, IS_CLK_INVERTED=BITS, IS_CLKDIV_INVERTED=BITS, **{f"IS_D{i}_INVERTED": BITS for i in range(1, width + 1)})
        fast, slow = d.random.choice(clocks)
        pins = {"CLK": fast, "CLKDIV": slow, "RST": d.state(), "OCE": d.state(), "TCE": d.state() if tristate else "1'b0", "TBYTEIN": "1'b0", "SHIFTIN1": "1'b0", "SHIFTIN2": "1'b0", "OQ": names[0]}
        pins |= {f"D{i}": d.state() if i <= width else "1'b0" for i in range(1, 9)}
        pins |= {f"T{i}": d.state() if tristate and i <= s["TRISTATE_WIDTH"] else "1'b0" for i in range(1, 5)}
        if tristate:
            pins["TQ"] = names[1]
            s |= {f"IS_T{i}_INVERTED": d.random.choice(BITS) for i in range(1, s["TRISTATE_WIDTH"] + 1)}
        d.cell("OSERDESE2", f"oserdes_{n}", s, pins)
        choice["register"] = s | {"CLK": fast}
        return choice
    # Both registers of a pin share their control set and reset type.
    s = d.pick(DDR_CLK_EDGE=["OPPOSITE_EDGE", "SAME_EDGE"], SRTYPE=["SYNC", "ASYNC"], IS_C_INVERTED=BITS)
    reset, line, flavor = d.random.choice(["R", "S", None]), d.state(), d.random.choice(list(REGISTERS))
    for name in names:
        if kind == "none":
            d.body.append(f"    assign {name} = {d.state()};")
        elif kind == "ff":
            choice[name[0]] = register(d, f"ff_{name}", flavor, "clock", line, s["IS_C_INVERTED"], d.state(), name)
        else:
            own = s | d.pick(INIT=BITS, IS_D1_INVERTED=BITS, IS_D2_INVERTED=BITS)
            pins = {"C": "clock", "CE": d.state(), "D1": d.state(), "D2": d.state(), "R": "1'b0", "S": "1'b0", "Q": name}
            if reset:
                pins[reset] = line
            d.cell("ODDR", f"oddr_{name}", own, pins)
            choice[name[0]] = own | {"reset": reset}
    return choice


CMT_SITES = ("X0Y0", "X0Y1", "X0Y2", "X1Y0", "X1Y1")


def clock_managers(d, sites=CMT_SITES):
    """MMCMs and PLLs at random sites. The fabric drives the write enable of the reconfiguration port on some of them."""
    choices = {}
    for kind, multiplier in (("MMCME2_ADV", "CLKFBOUT_MULT_F"), ("PLLE2_ADV", "CLKFBOUT_MULT")):
        for site in d.random.sample(list(sites), 2):
            name, driven = f"{kind}_{site}", d.random.random() < 0.5
            d.body.append(f"    wire feedback_{name};")
            zero = "1'b0"
            d.cell(kind, f"cell_{name}", {multiplier: "10.0" if kind[0] == "M" else 10, "CLKIN1_PERIOD": 10.0, "CLKIN2_PERIOD": 10.0},
                   {"CLKFBOUT": f"feedback_{name}", "CLKFBIN": f"feedback_{name}", "CLKIN1": "clock", "CLKIN2": zero, "CLKINSEL": "1'b1", "DCLK": "clock",
                    "DEN": d.state(), "DWE": d.state() if driven else zero, "RST": d.state(), "PWRDWN": zero, "LOCKED": d.out(f"locked_{name}")}, name)
            choices[name] = {"role": "clock manager", "DWE": "fabric" if driven else "tied low"}
    return choices


def generate(seed, pads, differential, managers=False, clock_bank="34", sites=CMT_SITES):
    d, choices, delays = Design(seed), {}, False
    units = [(a, b) for a, b in pads if b] if differential else [(p, None) for pair in pads for p in pair if p]
    for n, (first, second) in enumerate(units):
        if d.random.random() < 0.15:
            if d.random.random() < 0.5:
                choices[first["site"]] = {"role": "fabric delay", "bank": first["bank"], "tile": first["tile"]} | input_side(d, n, None, [("clock", "slow")], first["site"])
                delays = True
            continue
        # The ILOGIC takes OCLK from the OLOGIC clock, so a pin uses one clock pair. The BUFIO and BUFR of the clock pin reach only its own bank.
        clocks = [("clock", "slow")] + ([("io_clock", "region_clock")] if first["bank"] == clock_bank else [])
        clocks = [d.random.choice(clocks)]
        role = d.random.choice(["in", "in", "out", "out"] + ([] if second else ["inout"]))
        choice = {"role": role, "bank": first["bank"], "tile": first["tile"]}
        standard = "TMDS_33" if second else "LVCMOS33"
        ports = [f"p_{n}"] + ([f"m_{n}"] if second else [])
        direction = {"in": "input", "out": "output", "inout": "inout"}[role]
        d.ports += [f"{direction} wire {port}" for port in ports]
        d.pins += [f"set_property -dict {{PACKAGE_PIN {pad['pin']} IOSTANDARD {standard}}} [get_ports {port}]" for port, pad in zip(ports, (first, second))]
        pair = "DS" if second else ""
        if role != "out":
            at = len(d.body)
        if role != "in":
            choice |= output_side(d, n, role == "inout", clocks)
        both = [f".{{}}(p_{n})"] + ([f".{{}}(m_{n})"] if second else [])
        if role == "in":
            pins = ", ".join(x.format(y) for x, y in zip(both, ("I", "IB")))
            d.body.append(f"    {KEEP} IBUF{pair} pad_{n} ({pins}, .O(i_pad_{n}));")
        elif role == "out":
            pins = ", ".join(x.format(y) for x, y in zip(both, ("O", "OB")))
            d.body.append(f"    {KEEP} OBUF{pair} pad_{n} ({pins}, .I(o_pad_{n}));")
        else:
            pins = ", ".join(x.format(y) for x, y in zip(both, ("IO", "IOB")))
            d.body.append(f"    {KEEP} IOBUF{pair} pad_{n} ({pins}, .I(o_pad_{n}), .T(t_pad_{n}), .O(i_pad_{n}));")
        if role != "out":
            choice |= input_side(d, n, f"i_pad_{n}", clocks, first["site"])
            delays |= "IDELAYE2" in choice
            delay = choice.get("IOBDELAY")
            d.body.insert(at, f'    {f"""(* IOBDELAY = "{delay}" *) """ if delay else ""}wire i_pad_{n};')
        choices[first["site"]] = choice
        # Vivado drives LVCMOS33 with 12 mA and slow edges when nothing is set.
        choices[f"pad_{n}"] = {"primitive": {"in": "IBUF", "out": "OBUF", "inout": "IOBUF"}[role] + pair, "standard": standard, "site": first["site"]} | ({"DRIVE": 12, "SLEW": "SLOW"} if role != "in" and not second else {})
    if managers:
        choices |= clock_managers(d, sites)
    sinks = "{" + ", ".join(d.outputs) + "}"
    ports = "".join(f",\n    {port}" for port in d.ports)
    control = f"    wire ready; {KEEP} IDELAYCTRL control (.REFCLK(clock), .RST(state[0]), .RDY(ready));\n" if delays else "    wire ready = 0;\n"
    source = f"""module probe(input wire clk, input wire data, output wire led{ports});
    wire pad_clock, clock, slow, io_clock, region_clock;
    IBUF clock_pad (.I(clk), .O(pad_clock));
    BUFG global_clock (.I(pad_clock), .O(clock));
    reg divided = 0;
    always @(posedge clock) divided <= ~divided;
    BUFG slow_clock (.I(divided), .O(slow));
    BUFIO io_buffer (.I(pad_clock), .O(io_clock));
    BUFR #(.BUFR_DIVIDE("4")) region_buffer (.I(pad_clock), .CE(1'b1), .CLR(1'b0), .O(region_clock));
    {KEEP} reg [95:0] state = 0;
    always @(posedge clock) state <= {{state[94:0], data}};
{control}{chr(10).join(d.body)}
    reg result = 0;
    always @(posedge clock) result <= ^{{ready, {sinks}}};
    assign led = result;
endmodule
"""
    return source, "\n".join(d.pins) + "\n", choices


def read_pads(package_pins, reserved=RESERVED):
    """Usable pin pairs from a Project X-Ray package_pins.csv, with None for a missing partner."""
    pads = {}
    for row in csv.DictReader(package_pins):
        found = re.fullmatch(r"IO_L(\d+)([PN])_.*|IO_(\d+)_(\d+)", row["pin_function"])
        if found and row["pin"] not in reserved and row["site"].startswith("IOB"):
            pads.setdefault((row["bank"], found[1] or f"single-{found[3]}"), {})[found[2] or "P"] = row
    return [(pair.get("P") or pair["N"], pair.get("N") if "P" in pair else None) for pair in pads.values()]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("package_pins", type=Path, help="package_pins.csv of the part in a prjxray-db checkout")
    parser.add_argument("run", type=Path)
    parser.add_argument("--seeds", type=int, nargs="+", required=True)
    args = parser.parse_args()
    pads = read_pads(args.package_pins.open())
    args.run.mkdir(exist_ok=True)
    for seed in args.seeds:
        source, pins, choices = generate(seed, pads, seed % 4 == 3)
        folder = args.run / f"io-{seed}"
        folder.mkdir()
        (folder / "probe.v").write_text(source)
        (folder / "pins.xdc").write_text(pins)
        (folder / "choices.json").write_text(json.dumps(choices, indent=2) + "\n")


if __name__ == "__main__":
    main()
