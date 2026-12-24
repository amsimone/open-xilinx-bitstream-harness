#!/usr/bin/env python3
"""Test hard blocks of a Basys 3 against the simulation models of AMD: one design with every pin of the blocks on a JTAG register.

design <folder> <n>        the circuit with the settings of each variant in a folder of its own, for build_bench.tcl
variants <folder> <n>      random legal settings and input patterns for n variants, and the simulation of each. Every setting is also
                           simulated with another value, to know whether the patterns can tell the difference.

One exchange of the register sets the inputs, then the two clock levels, and returns the outputs of the step before. The clocks are
register outputs, so the circuit has no timing limits and rising and falling edges can be told apart.
"""

import argparse
import json
from pathlib import Path
import random
import re

DSP_IN = dict(A=30, B=18, C=48, D=25, ALUMODE=4, CARRYIN=1, CARRYINSEL=3, INMODE=5, OPMODE=7, CEA1=1, CEA2=1, CEAD=1, CEALUMODE=1, CEB1=1, CEB2=1, CEC=1, CECARRYIN=1, CECTRL=1, CED=1,
              CEINMODE=1, CEM=1, CEP=1, RSTA=1, RSTALLCARRYIN=1, RSTALUMODE=1, RSTB=1, RSTC=1, RSTCTRL=1, RSTD=1, RSTINMODE=1, RSTM=1, RSTP=1)
DSP_OUT = dict(P=48, CARRYOUT=4, PATTERNDETECT=1, PATTERNBDETECT=1, OVERFLOW=1, UNDERFLOW=1)


def ram_pins(data):
    parity, address = data // 8, 15 if data == 32 else 14
    pins = dict(ADDRARDADDR=address, ADDRBWRADDR=address, DIADI=data, DIBDI=data, DIPADIP=parity, DIPBDIP=parity, WEA=parity, WEBWE=2 * parity, ENARDEN=1, ENBWREN=1, REGCEAREGCE=1, REGCEB=1,
                RSTRAMARSTRAM=1, RSTRAMB=1, RSTREGARSTREG=1, RSTREGB=1)
    return pins, dict(DOADO=data, DOBDO=data, DOPADOP=parity, DOPBDOP=parity)


def fifo_pins(data, count, both):
    return dict(DI=data, DIP=data // 8, RDEN=1, WREN=1, RST=1) | (dict(RSTREG=1, REGCE=1) if both else {}), dict(DO=data, DOP=data // 8, EMPTY=1, FULL=1, ALMOSTEMPTY=1, ALMOSTFULL=1, RDERR=1, WRERR=1, RDCOUNT=count, WRCOUNT=count)


ECC_IN, ECC_OUT = dict(INJECTDBITERR=1, INJECTSBITERR=1), dict(DBITERR=1, SBITERR=1, ECCPARITY=8)
RAM36, RAM18 = ram_pins(32), ram_pins(16)
FIFO36, FIFO18, SYNC36, SYNC18 = fifo_pins(64, 13, False), fifo_pins(32, 12, False), fifo_pins(64, 13, True), fifo_pins(32, 12, True)
WIDE = lambda n, wide: {f"{n}{i}": 8 if wide or i in (5, 6) else 4 for i in range(10)}
IO_FIFO = dict(RDEN=1, WREN=1, RESET=1), dict(EMPTY=1, FULL=1, ALMOSTEMPTY=1, ALMOSTFULL=1)
RAM_CLOCKS, FIFO_CLOCKS, SYNC_CLOCKS = dict(CLKARDCLK="a", CLKBWRCLK="b"), dict(RDCLK="a", WRCLK="b"), dict(RDCLK="a", WRCLK="a")
# name: primitive, inputs, outputs, clocks
BLOCKS = {
    "dsp": ("DSP48E1", DSP_IN, DSP_OUT, dict(CLK="a")),
    "dsp2": ("DSP48E1", DSP_IN, DSP_OUT, dict(CLK="a")),
    "ram36": ("RAMB36E1", *RAM36, RAM_CLOCKS),
    "ram18": ("RAMB18E1", *RAM18, RAM_CLOCKS),
    "wide36": ("RAMB36E1", RAM36[0] | ECC_IN, RAM36[1] | ECC_OUT | dict(RDADDRECC=9), dict(CLKARDCLK="a", CLKBWRCLK="a")),
    "fifo36": ("FIFO36E1", FIFO36[0] | ECC_IN, FIFO36[1] | ECC_OUT, FIFO_CLOCKS),
    "fifo18": ("FIFO18E1", *FIFO18, FIFO_CLOCKS),
    "sync36": ("FIFO36E1", SYNC36[0] | ECC_IN, SYNC36[1] | ECC_OUT, SYNC_CLOCKS),
    "sync18": ("FIFO18E1", *SYNC18, SYNC_CLOCKS),
    "in_fifo": ("IN_FIFO", IO_FIFO[0] | WIDE("D", False), IO_FIFO[1] | WIDE("Q", True), FIFO_CLOCKS),
    "out_fifo": ("OUT_FIFO", IO_FIFO[0] | WIDE("D", True), IO_FIFO[1] | WIDE("Q", False), FIFO_CLOCKS),
    "shift": ("SRLC32E", dict(A=5, CE=1, D=1), dict(Q=1, Q31=1), dict(CLK="a")),
}
# Settings that no random choice changes.
FIXED = {"dsp": {"USE_PATTERN_DETECT": "PATDET"}, "dsp2": {"USE_PATTERN_DETECT": "PATDET", "B_INPUT": "CASCADE"}, "ram36": {"RAM_MODE": "TDP"}, "ram18": {"RAM_MODE": "TDP"},
         "fifo36": {"EN_SYN": "FALSE", "DO_REG": 1}, "fifo18": {"EN_SYN": "FALSE", "DO_REG": 1}, "sync36": {"EN_SYN": "TRUE"}, "sync18": {"EN_SYN": "TRUE"},
         "wide36": {"RAM_MODE": "SDP", "READ_WIDTH_A": 72, "WRITE_WIDTH_B": 72, "READ_WIDTH_B": 0, "WRITE_WIDTH_A": 0}, "shift": {"INIT": "32'h9e3779b9"}}
CASCADE = dict(BCOUT="BCIN", ACOUT="ACIN", PCOUT="PCIN", CARRYCASCOUT="CARRYCASCIN", MULTSIGNOUT="MULTSIGNIN")
CASCADE_WIDTH = dict(BCOUT=18, ACOUT=30, PCOUT=48, CARRYCASCOUT=1, MULTSIGNOUT=1)
BIT = ["1'b0", "1'b1"]


def number(value):
    return int(value.split("'")[1][1:], {"h": 16, "b": 2, "d": 10}[value.split("'")[1][0]]) if isinstance(value, str) else value


def settings_of(block, r):
    """Random legal settings of a block."""
    flag = lambda: r.choice(["FALSE", "TRUE"])
    sparse = lambda width: f"{width}'h{r.choice([r.getrandbits(width), r.getrandbits(width) & r.getrandbits(width) & r.getrandbits(width), r.getrandbits(width) | r.getrandbits(width) | r.getrandbits(width)]):x}"
    if block.startswith("dsp"):
        s = {name: r.choice([0, 1]) for name in ("ADREG", "ALUMODEREG", "CARRYINREG", "CARRYINSELREG", "CREG", "DREG", "INMODEREG", "MREG", "OPMODEREG", "PREG")}
        s |= {name: r.choice([0, 1, 2]) for name in ("AREG", "BREG")}
        s |= {f"{x}CASCREG": s[f"{x}REG"] if s[f"{x}REG"] < 2 else r.choice([1, 2]) for x in "AB"}
        s |= {"USE_MULT": r.choice(["MULTIPLY", "MULTIPLY", "DYNAMIC", "NONE"]), "USE_DPORT": flag(), "USE_SIMD": "ONE48"}
        if s["USE_MULT"] == "NONE":
            s["MREG"], s["USE_SIMD"] = 0, r.choice(["ONE48", "TWO24", "FOUR12"])
        s |= {"SEL_PATTERN": r.choice(["PATTERN", "PATTERN", "C"]), "SEL_MASK": r.choice(["MASK", "MASK", "C", "ROUNDING_MODE1", "ROUNDING_MODE2"]), "PATTERN": sparse(48)}
        s |= {"AUTORESET_PATDET": r.choice(["NO_RESET", "RESET_MATCH", "RESET_NOT_MATCH"]) if s["PREG"] else "NO_RESET"}
        s |= {"MASK": f"48'h{(1 << 48) - 1 ^ sum(1 << r.randrange(48) for _ in range(1)) ^ (1 << r.randrange(48) if r.random() < .5 else 0):x}"}
        return s | {f"IS_{pin}_INVERTED": f"{width}'h{r.getrandbits(width):x}" for pin, width in (("ALUMODE", 4), ("CARRYIN", 1), ("CLK", 1), ("INMODE", 5), ("OPMODE", 7))}
    inverted = lambda pins: {f"IS_{pin}_INVERTED": r.choice(BIT) for pin in pins.split()}
    if block in ("ram36", "ram18", "wide36"):
        limit, widths = (18, [1, 2, 4, 9, 18]) if block == "ram18" else (36, [1, 2, 4, 9, 18, 36])
        s = {"DOA_REG": r.choice([0, 1]), "DOB_REG": r.choice([0, 1])} | inverted("CLKARDCLK CLKBWRCLK ENARDEN ENBWREN RSTRAMARSTRAM RSTRAMB RSTREGARSTREG RSTREGB")
        s |= {f"RSTREG_PRIORITY_{p}": r.choice(["RSTREG", "REGCE"]) for p in "AB"} | {f"WRITE_MODE_{p}": r.choice(["WRITE_FIRST", "READ_FIRST", "NO_CHANGE"]) for p in "AB"}
        s |= {name: f"{limit}'h{r.getrandbits(limit):x}" for name in ("INIT_A", "INIT_B", "SRVAL_A", "SRVAL_B")} | {f"INIT_{n:02X}": f"256'h{r.getrandbits(256):x}" for n in (0, 1)} | {"INITP_00": f"256'h{r.getrandbits(256):x}"}
        if block != "wide36":
            return s | {f"{k}_WIDTH_{p}": r.choice(widths) for k in ("READ", "WRITE") for p in "AB"}
        s |= {"DOB_REG": s["DOA_REG"], "RSTREG_PRIORITY_B": s["RSTREG_PRIORITY_A"], "IS_CLKBWRCLK_INVERTED": s["IS_CLKARDCLK_INVERTED"], "EN_ECC_READ": flag(), "EN_ECC_WRITE": flag()}
        ecc = "TRUE" in (s["EN_ECC_READ"], s["EN_ECC_WRITE"])
        s["WRITE_MODE_A"] = s["WRITE_MODE_B"] = "READ_FIRST" if ecc else r.choice(["READ_FIRST", "WRITE_FIRST"])
        if s["EN_ECC_WRITE"] == "FALSE":
            s["EN_ECC_READ"] = "FALSE"  # the model stops at a wrong parity
        return s | ({name: "36'h0" for name in ("INIT_A", "INIT_B", "SRVAL_A", "SRVAL_B")} | {name: "256'h0" for name in ("INIT_00", "INIT_01", "INITP_00")} if ecc else {})
    if block[:4] in ("fifo", "sync"):
        size, both = int(block[4:]), block.startswith("sync")
        width = r.choice([4, 9, 18, 36, 72][:5 if size == 36 else 4])
        wide = width == 2 * size
        words = size * 1024 // width if width > 4 else size * 1024 * 8 // 9 // 4
        s = {"DATA_WIDTH": width, "FIFO_MODE": f"FIFO{size}_{size * 2}" if wide else f"FIFO{size}", "ALMOST_EMPTY_OFFSET": f"13'h{r.randrange(8, 40):x}", "ALMOST_FULL_OFFSET": f"13'h{words - r.randrange(20, 60):x}"}
        s |= {"DO_REG": r.choice([0, 1])} if both else {"FIRST_WORD_FALL_THROUGH": flag()}
        s |= inverted("RDCLK WRCLK RDEN WREN RST")
        if both:
            s["IS_WRCLK_INVERTED"] = s["IS_RDCLK_INVERTED"]
        if size == 36 and wide and r.random() < 0.5:
            s |= r.choice([{"EN_ECC_READ": "FALSE", "EN_ECC_WRITE": "TRUE"}, {"EN_ECC_READ": "TRUE", "EN_ECC_WRITE": "TRUE"}])
        elif both and s["DO_REG"]:
            s |= {name: f"{size * 2}'h{r.getrandbits(size * 2):x}" for name in ("INIT", "SRVAL")} | inverted("RSTREG")
        return s
    if block in ("in_fifo", "out_fifo"):
        s = {"ARRAY_MODE": f"ARRAY_MODE_{r.choice(['4_X_8', '4_X_4'] if block == 'in_fifo' else ['8_X_4', '4_X_4'])}", "ALMOST_EMPTY_VALUE": r.choice([1, 2]), "ALMOST_FULL_VALUE": r.choice([1, 2])}
        return s | ({"OUTPUT_DISABLE": flag()} if block == "out_fifo" else {})
    return {}


def literal(value):
    return f'"{value}"' if isinstance(value, str) and "'" not in value else str(value)


def cell(block, name, settings, ins, outs, clocks, extra=""):
    """Verilog of a block. ins and outs are vectors, filled in the order of the pins."""
    kind, inputs, outputs, clock = BLOCKS[block]
    pins, at = [], 0
    for table, vector in ((inputs, ins), (outputs, outs)):
        at = 0
        for pin, width in table.items():
            pins.append(f".{pin}({{1'b1, {vector}[{at + width - 1}:{at}]}})" if kind == "RAMB36E1" and pin.startswith("ADDR") else f".{pin}({vector}[{at + width - 1}:{at}])")
            at += width
    if "FIFO" in kind and "RST" in inputs and "REGCE" not in inputs:
        pins += [".REGCE(1'b1)", ".RSTREG(1'b0)"]
    pins += [f".{pin}({clocks}[{'ab'.index(c)}])" for pin, c in clock.items()]
    parameters = ", ".join(f".{k}({literal(v)})" for k, v in (FIXED.get(block, {}) | settings).items())
    return f"{kind} #({parameters}) {name} ({', '.join(pins)}{extra});"


def width(block, side):
    return sum(BLOCKS[block][side].values())


def cascade(first, second):
    """The wires between the two DSP blocks, and the pins that use them."""
    wires = "".join(f"wire [{CASCADE_WIDTH[o] - 1}:0] {first}_{o}; " for o in CASCADE)
    return wires, "".join(f", .{o}({first}_{o})" for o in CASCADE), "".join(f", .{i}({first}_{o})" for o, i in CASCADE.items())


def design(folder, settings):
    folder.mkdir(parents=True, exist_ok=True)
    body, at_in, at_out, shared = [], 0, 0, None
    wires, out, into = cascade("dsp", "dsp2")
    body.append(wires)
    for block in BLOCKS:
        if block == "dsp2":
            start = shared
        else:
            start, at_in = at_in, at_in + width(block, 1)
        if block == "dsp":
            shared = start
        body.append(f"    wire [{width(block, 1) - 1}:0] {block}_i = drive[{start + width(block, 1) - 1}:{start}]; wire [{width(block, 2) - 1}:0] {block}_o; assign all[{at_out + width(block, 2) - 1}:{at_out}] = {block}_o;")
        body.append('    (* DONT_TOUCH = "TRUE" *) ' + cell(block, block, settings[block], f"{block}_i", f"{block}_o", "clocks", out if block == "dsp" else into if block == "dsp2" else ""))
        at_out += width(block, 2)
    size = (max(at_in + 2, at_out + 8) + 7) // 8 * 8
    body.append(f"    assign all[W-9:{at_out}] = 0; assign all[W-1:W-8] = 8'h5A;")
    (folder / "bench.v").write_text(f"""module bench (input wire clk, output wire led);
    localparam W = {size};
    wire pad, clock; IBUF pad_buffer (.I(clk), .O(pad)); BUFG clock_buffer (.I(pad), .O(clock));
    wire capture, drck, sel, shift, tdi, update; reg [W-1:0] chain = 0; wire [W-1:0] all;
    BSCANE2 #(.JTAG_CHAIN(1)) port (.CAPTURE(capture), .DRCK(drck), .RESET(), .RUNTEST(), .SEL(sel), .SHIFT(shift), .TCK(), .TDI(tdi), .TMS(), .UPDATE(update), .TDO(chain[0]));
    always @(posedge drck) chain <= shift ? {{tdi, chain[W-1:1]}} : all;
    // Inputs first, then clock a, then clock b.
    (* DONT_TOUCH = "TRUE" *) reg [W-3:0] drive = 0; (* DONT_TOUCH = "TRUE" *) reg [1:0] level = 0; wire [1:0] clocks;
    (* ASYNC_REG = "TRUE" *) reg [2:0] seen = 0; reg [11:0] steps = 0;
    always @(posedge clock) begin
        seen <= {{seen[1:0], update & sel}}; steps <= {{steps[10:0], seen[1] & ~seen[2]}};
        if (steps[0]) drive <= chain[W-3:0];
        if (steps[6]) level[0] <= chain[W-2];
        if (steps[11]) level[1] <= chain[W-1];
    end
    BUFG buffer_a (.I(level[0]), .O(clocks[0])); BUFG buffer_b (.I(level[1]), .O(clocks[1]));
    assign led = steps[0];
{chr(10).join(body)}
endmodule
""")
    (folder / "bench.xdc").write_text("\n".join(["set_property -dict {PACKAGE_PIN W5 IOSTANDARD LVCMOS33} [get_ports clk]", "set_property -dict {PACKAGE_PIN U16 IOSTANDARD LVCMOS33} [get_ports led]",
        "create_clock -period 10 [get_ports clk]", "create_clock -period 30 [get_pins port/DRCK]", "create_clock -period 1000 [get_pins buffer_a/O]", "create_clock -period 1000 [get_pins buffer_b/O]",
        "set_clock_groups -asynchronous -group clk -group [get_clocks -of_objects [get_pins port/DRCK]] -group [get_clocks -of_objects [get_pins buffer_a/O]] -group [get_clocks -of_objects [get_pins buffer_b/O]]",
        "set_property CFGBVS VCCO [current_design]", "set_property CONFIG_VOLTAGE 3.3 [current_design]"]) + "\n")
    (folder / "layout.json").write_text(json.dumps({"width": size, "inputs": at_in, "outputs": at_out}) + "\n")


def modes(model):
    """(CARRYINSEL, OPMODE, needs PREG) of every combination that the simulation model of AMD accepts."""
    found = re.findall(r"^\s*10'b([01]{10}) :\s*(if \(PREG != 1\))?", model.read_text(), re.M)
    return sorted({(int(code[7:], 2), int(code[:7], 2), bool(needs)) for code, needs in found})


def operations(table, settings):
    """The (CARRYINSEL, OPMODE) pairs that all these settings allow."""
    result = []
    for carry, mode, needs in table:
        if (mode & 3 == 1) != (mode >> 2 & 3 == 1):
            continue  # half of the multiplier, which another check of the model rejects
        if mode >> 4 == 7:
            continue  # not in the documentation
        multiply = mode & 15 == 5
        needs |= mode & 3 == 2 or mode >> 4 in (2, 4, 6)  # P goes back in
        if all((s["PREG"] or not (needs or carry in (4, 5, 7))) and not (multiply and s["USE_MULT"] == "NONE") and not (mode & 3 == 3 and s["USE_MULT"] == "MULTIPLY") for s in settings):
            result.append((carry, mode))
    # Registers of different depth mix two modes for one clock, and the documentation allows no such mixture. The carry of a multiplication
    # is not defined either, so it does not go back in.
    if any(s["CARRYINSELREG"] != s["OPMODEREG"] for s in settings):
        result = [pair for pair in result if pair[0] == 0]
    if any(s["USE_MULT"] != "NONE" for s in settings):
        result = [pair for pair in result if pair[0] != 4]
    # Every carry source should have its turn, although most combinations have none.
    return [[pair for pair in result if pair[0] == carry] for carry in sorted({carry for carry, _ in result}) if carry != 2]


def patterns(block, settings, r, steps):
    """One dictionary of pin values per step. The clocks belong to the caller."""
    kind, pins, _, _ = BLOCKS[block]
    invert = lambda pin: number(settings.get(f"IS_{pin}_INVERTED", 0))
    result, now = [], {}
    busy = 0.5
    for step in range(steps):
        new = {}
        for pin, size in pins.items():
            new[pin] = r.choice([r.getrandbits(size)] * 4 + [0, (1 << size) - 1, r.getrandbits(size) & r.getrandbits(size) & r.getrandbits(size)])
            if pin.startswith("CE") or pin.startswith("REGCE") or pin in ("ENARDEN", "ENBWREN"):
                new[pin] = int(r.random() < 0.85) ^ invert(pin)
            elif pin.startswith("RST"):
                new[pin] = int(r.random() < 0.05) ^ invert(pin)
            elif pin.startswith("INJECT"):
                new[pin] = int(r.random() < 0.1)
        if block == "dsp":
            if step % 5 == 0:
                carry, mode = r.choice(r.choice(settings["legal"]))
                logic = mode & 15 != 5 and mode >> 2 & 3 in (0, 2) and carry == 0 and settings["logic"] and r.random() < 0.3
                keep = {"OPMODE": mode ^ invert("OPMODE"), "CARRYINSEL": carry, "ALUMODE": r.choice([4, 5, 6, 7, 12, 13, 14, 15] if logic else [0, 0, 1, 2, 3]) ^ invert("ALUMODE")}
            new |= keep
            if settings["logic"]:  # a late ALUMODE would mix a logic mode with a multiplication
                new["CEALUMODE"] = new["CECTRL"] ^ invert("CECTRL") ^ invert("CEALUMODE")
        if kind.startswith("RAMB"):
            for pin in ("ADDRARDADDR", "ADDRBWRADDR"):
                new[pin] = r.getrandbits(9) | r.choice([0, 0, 0, 1 << 13])
            if block == "wide36":
                new["WEA"] = 0
                new["WEBWE"] = 255 if settings.get("EN_ECC_WRITE") == "TRUE" else new["WEBWE"]
        if "FIFO" in kind:
            if step % 150 == 0:
                busy = r.choice([0.1, 0.5, 0.9, 0.98, 0.02])
            quiet = step < 60
            reset = "RESET" if "RESET" in pins else "RST"
            new[reset] = int(8 <= step < 44) ^ invert(reset)
            new["WREN"] = int(not quiet and r.random() < busy) ^ invert("WREN")
            new["RDEN"] = int(not quiet and r.random() < 1 - busy) ^ invert("RDEN")
        now = new
        result.append(new)
    return result


LINKED = {"DOA_REG": "DOB_REG", "RSTREG_PRIORITY_A": "RSTREG_PRIORITY_B", "IS_CLKARDCLK_INVERTED": "IS_CLKBWRCLK_INVERTED", "WRITE_MODE_A": "WRITE_MODE_B"}


def legal(block, s):
    if block.startswith("dsp"):
        return (not (s["USE_MULT"] == "NONE" and s["MREG"])) and (s["USE_SIMD"] == "ONE48" or s["USE_MULT"] == "NONE") and (s["PREG"] or s["AUTORESET_PATDET"] == "NO_RESET")
    if block == "wide36":
        if s["EN_ECC_WRITE"] == "FALSE":
            return s["EN_ECC_READ"] == "FALSE"
        return s["WRITE_MODE_A"] == "READ_FIRST" and not any(number(value) for name, value in s.items() if name.startswith(("INIT", "SRVAL")))
    if block.startswith("sync"):
        return (s["DO_REG"] or "INIT" not in s) and (s.get("EN_ECC_WRITE"), s.get("EN_ECC_READ")) != ("FALSE", "TRUE")
    return True


def mutants(block, settings, r):
    """Each setting with another value, as far as the rest allows it."""
    for name in settings:
        # The model stops when a FIFO is used without a reset, and loops without end in an illegal DSP mode.
        if name in ("FIFO_MODE", "ACASCREG", "BCASCREG", "DATA_WIDTH", "IS_OPMODE_INVERTED") or block == "wide36" and name in LINKED.values() or block[:4] in ("fifo", "sync") and name.startswith("IS_"):
            continue
        for _ in range(100):
            drawn = settings_of(block, r)
            other = drawn.get(name)
            if other is None or other == settings[name] or drawn.get("DATA_WIDTH") != settings.get("DATA_WIDTH"):
                continue
            changed = settings | {name: other}
            if block == "wide36" and name in LINKED:
                changed[LINKED[name]] = other
            if name in ("AREG", "BREG"):
                changed[f"{name[0]}CASCREG"] = min(other, 1) if other < 2 else 2
            if legal(block, changed):
                yield name, changed
                break


def instance(block, i, chosen):
    """Verilog of case i between the vectors i<i> and o<i>, with the clocks c<i>. The DSP case holds both blocks."""
    if block != "dsp":
        return ["  " + cell(block, f"d{i}", chosen[block], f"i{i}", f"o{i}", f"c{i}")]
    outs = width("dsp", 2)
    wires, out, into = cascade(f"x{i}", "")
    zero = "".join(f", .{pin}({CASCADE_WIDTH[o]}'b0)" for o, pin in CASCADE.items())
    return [f"  wire [{outs - 1}:0] p{i}, q{i}; assign o{i} = {{q{i}, p{i}}}; {wires}", "  " + cell("dsp", f"d{i}", chosen["dsp"], f"i{i}", f"p{i}", f"c{i}", out + zero),
            "  " + cell("dsp2", f"e{i}", chosen["dsp2"], f"i{i}", f"q{i}", f"c{i}", into)]


def bench(folder, block, cases, steps):
    """A testbench with one instance per case: (tag, settings by block, pattern file)."""
    ins, outs = width(block, 1), width(block, 2) * (2 if block == "dsp" else 1)
    text = ["`timescale 1ps/1ps", "module tb;", "  integer k; event apply, edge_a, edge_b, sample;",
            f"  initial begin #200000; for (k = 0; k < {steps}; k = k + 1) begin #20000 ->apply; #20000 ->edge_a; #20000 ->edge_b; #40000 ->sample; end #1000 $finish; end"]
    for i, (tag, chosen, file) in enumerate(cases):
        text += [f"  reg [{ins + 1}:0] m{i} [0:{steps - 1}]; reg [{ins + 1}:0] v{i} = 0; reg [{ins - 1}:0] i{i} = 0; reg [1:0] c{i} = 0; wire [{outs - 1}:0] o{i}; integer f{i};",
                 f'  initial begin $readmemb("{file}", m{i}); i{i} = m{i}[0][{ins - 1}:0]; f{i} = $fopen("{tag}.out", "w"); #150000 $fdisplay(f{i}, "%b", o{i}); end',
                 f"  always @(apply) begin v{i} = m{i}[k]; i{i} = v{i}[{ins - 1}:0]; end",
                 f"  always @(edge_a) c{i}[0] = v{i}[{ins}];",
                 f"  always @(edge_b) c{i}[1] = v{i}[{ins + 1}];",
                 f'  always @(sample) $fdisplay(f{i}, "%b", o{i});', *instance(block, i, chosen)]
    (folder / "tb.v").write_text("\n".join(text) + "\nendmodule\n")


def choose(seed, variant):
    """Settings of all blocks. The two DSP blocks share their inputs."""
    r = random.Random(f"{seed}-{variant}")
    chosen = {block: settings_of(block, r) for block in BLOCKS}
    while not legal("dsp2", new := chosen["dsp2"] | {name: chosen["dsp"][name] for name in ("USE_MULT", "PREG", "IS_OPMODE_INVERTED", "IS_ALUMODE_INVERTED")}):
        chosen["dsp2"] = settings_of("dsp2", r)
    chosen["dsp2"] = new
    return chosen


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("design", "variants"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("count", type=int, nargs="?", default=24)
    parser.add_argument("--steps", type=int, default=3000)
    parser.add_argument("--seed", default="bench-1")
    parser.add_argument("--share", type=float, default=0.25, help="part of the settings to simulate with another value, per variant")
    parser.add_argument("--unisims", type=Path, help="directory of the simulation models, with DSP48E1.v")
    args = parser.parse_args()
    if args.action == "design":
        for variant in range(args.count):
            design(args.folder / str(variant), choose(args.seed, variant))
        return
    table, everything = modes(args.unisims / "DSP48E1.v"), []
    cases = {block: [] for block in BLOCKS if block != "dsp2"}
    for variant in range(args.count):
        chosen, r = choose(args.seed, variant), random.Random(f"{args.seed}-{variant}-patterns")
        everything.append(chosen)
        level, clocks = [0, 0], []
        for step in range(args.steps):
            if step >= 4:  # both clocks run during the reset of the FIFOs, later at random
                level[0] ^= int(step < 64 or r.random() < 0.9)
                level[1] ^= int(step < 64 or r.random() < 0.8)
            clocks.append(f"{level[1]}{level[0]}")
        for block in cases:
            folder, inputs = args.folder / block, BLOCKS[block][1]
            folder.mkdir(parents=True, exist_ok=True)
            own = chosen[block] | ({"legal": operations(table, [chosen["dsp"], chosen["dsp2"]]), "logic": all(chosen[d]["ALUMODEREG"] == chosen[d]["OPMODEREG"] for d in ("dsp", "dsp2"))} if block == "dsp" else {})
            lines = []
            for clock, pins in zip(clocks, patterns(block, own, r, args.steps)):
                lines.append(clock + "".join(f"{pins[pin]:0{size}b}" for pin, size in reversed(inputs.items())))
            (folder / f"{variant}.in").write_text("\n".join(lines) + "\n")
            cases[block].append((f"{variant}", chosen, f"{variant}.in"))
            for name in ("dsp", "dsp2") if block == "dsp" else (block,):
                for field, other in mutants(name, chosen[name], r):
                    if block == "dsp" and operations(table, [other, chosen["dsp" if name == "dsp2" else "dsp2"], chosen[name]]) != own["legal"]:
                        continue
                    if r.random() < args.share:
                        cases[block].append((f"{variant}-{name}-{field}", chosen | {name: other}, f"{variant}.in"))
    (args.folder / "settings.json").write_text(json.dumps(everything, indent=1) + "\n")
    for block, table in cases.items():
        bench(args.folder / block, block, table, args.steps)
        print(block, len(table), "cases")


if __name__ == "__main__":
    main()
