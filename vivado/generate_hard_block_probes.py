#!/usr/bin/env python3
"""Generate random hard block designs for random_probe.tcl and associate_fields.py.

Families: ram (RAMB36E1, RAMB18E1, FIFO36E1, FIFO18E1 and cascaded pairs), serdes (cascaded ISERDESE2 and OSERDESE2, OFB loops),
phy (PHASER_REF, phasers and PHY_CONTROL),
phybase (the same with default settings), fabric (I/O logic clocked from fabric registers), io (the designs of generate_io_logic_probes.py) and clocks (IN_FIFO, OUT_FIFO,
BUFG chains, BUFHCE and STARTUPE2). choices.json maps each cell name to its settings, or for io each site.
"""

import argparse
import json
from pathlib import Path
import random
import re

from generate_io_logic_probes import generate, read_pads
from generate_unmapped_probes import IN_SETTINGS, OUT_SETTINGS

BITS = ["1'b0", "1'b1"]
# Ports, the bank of the clock pin, and the clock region rows of the CMT columns and of BUFHCE.
BOARDS = {"xc7a35tcpg236-1": {"ports": {"clk": "W5", "data": "V17", "led": "U16"}, "bank": "34", "columns": (3, 2), "rows": 5},
          "xc7z020clg400-1": {"ports": {"clk": "H16", "data": "M20", "led": "R14"}, "bank": "35", "columns": (1, 3), "rows": 3},
          # Software-only ports: the NiteFury constraints name no pin for a fabric clock.
          "xc7a200tfbg484-2": {"ports": {"clk": "K4", "data": "H3", "led": "G3"}, "bank": "35", "columns": (5, 5), "rows": 5},
          "xc7a200tffg1156-1": {"ports": {"clk": "R6", "data": "M7", "led": "M6"}, "bank": "35", "columns": (5, 5), "rows": 5}}


class Design:
    def __init__(self, name, part):
        self.random, self.part = random.Random(name), part
        self.body, self.outputs, self.ports, self.pins, self.choices, self.bit = [], [], [], [], {}, 0

    def state(self, width=1):
        bits = []
        for _ in range(width):
            self.bit += 1
            bits.append(f"state[{self.bit % 192}]")
        return bits[0] if width == 1 else "{" + ", ".join(bits) + "}"

    def pick(self, **options):
        return {key: self.random.choice(values) for key, values in options.items()}

    def value(self, width):
        return f"{width}'h{self.random.getrandbits(width):x}"

    def wire(self, name, width=1, observe=True):
        self.body.append(f"    wire [{width - 1}:0] {name};")
        if observe:
            self.outputs.append(name)
        return name

    def cell(self, kind, name, settings, pins, notes=None, site=None):
        text = lambda v: f'"{v}"' if isinstance(v, str) and "'" not in v else str(v)
        parameters = ", ".join(f".{k}({text(v)})" for k, v in settings.items())
        place = f', LOC = "{site}"' if site else ""
        self.body.append(f'    (* DONT_TOUCH = "TRUE"{place} *) {kind} #({parameters}) {name} ({", ".join(f".{k}({v})" for k, v in pins.items())});')
        self.choices[name] = {"primitive": kind} | {k: v for k, v in settings.items() if not k.startswith(("INIT_0", "INITP"))} | (notes or {})

    def write(self, folder, head=""):
        board = BOARDS[self.part]["ports"]
        self.pins += [f"set_property -dict {{PACKAGE_PIN {pin} IOSTANDARD LVCMOS33}} [get_ports {port}]" for port, pin in board.items()]
        self.pins.append("create_clock -period 20 [get_ports clk]")
        folder.mkdir()
        ports = "".join(f", {port}" for port in self.ports)
        (folder / "probe.v").write_text(f"""module probe(input wire clk, input wire data, output wire led{ports});
    wire pad_clock, clock, slow;
    IBUF clock_pad (.I(clk), .O(pad_clock));
    BUFG global_clock (.I(pad_clock), .O(clock));
    reg divided = 0;
    always @(posedge clock) divided <= ~divided;
    BUFG slow_clock (.I(divided), .O(slow));
    (* DONT_TOUCH = "TRUE" *) reg [191:0] state = 0;
    always @(posedge clock) state <= {{state[190:0], data}};
{head}{chr(10).join(self.body)}
    reg result = 0;
    always @(posedge clock) result <= ^{{state[191], {", ".join(self.outputs) or "1'b0"}}};
    assign led = result;
endmodule
""")
        (folder / "pins.xdc").write_text("\n".join(self.pins) + "\n")
        (folder / "choices.json").write_text(json.dumps(self.choices, indent=1) + "\n")


def block_ram(d, name, size, extension="NONE", chain=None, top=None):
    """A RAMB36E1 or RAMB18E1 with random legal settings."""
    big = size == 36
    full, limit, primitive = (72, 36, "RAMB36E1") if big else (36, 18, "RAMB18E1")
    widths = [1, 2, 4, 9, 18] + ([36] if big else [])
    mode = "TDP" if extension != "NONE" else d.random.choice(["TDP", "TDP", "SDP"])
    s = {"RAM_MODE": mode}
    ecc = False
    if extension != "NONE":
        s |= {f"{k}_WIDTH_{p}": 1 for k in ("READ", "WRITE") for p in "AB"} | {"RAM_EXTENSION_A": extension, "RAM_EXTENSION_B": extension}
    elif mode == "SDP":
        s |= {"READ_WIDTH_A": full, "WRITE_WIDTH_B": full, "READ_WIDTH_B": 0, "WRITE_WIDTH_A": 0}
        if big:
            s |= d.pick(EN_ECC_READ=["FALSE", "TRUE"], EN_ECC_WRITE=["FALSE", "TRUE"])
            ecc = "TRUE" in (s["EN_ECC_READ"], s["EN_ECC_WRITE"])
    else:
        s |= {f"{k}_WIDTH_{p}": d.random.choice(widths + [0]) for k in ("READ", "WRITE") for p in "AB"}
        if not s["READ_WIDTH_A"] and not s["READ_WIDTH_B"]:
            s["READ_WIDTH_A"] = d.random.choice(widths)
    s |= d.pick(DOA_REG=[0, 1], DOB_REG=[0, 1], RDADDR_COLLISION_HWCONFIG=["DELAYED_WRITE", "PERFORMANCE"], RSTREG_PRIORITY_A=["RSTREG", "REGCE"],
                RSTREG_PRIORITY_B=["RSTREG", "REGCE"], WRITE_MODE_A=["WRITE_FIRST", "READ_FIRST", "NO_CHANGE"], WRITE_MODE_B=["WRITE_FIRST", "READ_FIRST", "NO_CHANGE"],
                **{f"IS_{pin}_INVERTED": BITS for pin in "CLKARDCLK CLKBWRCLK ENARDEN ENBWREN RSTRAMARSTRAM RSTRAMB RSTREGARSTREG RSTREGB".split()})
    if mode == "SDP":
        s["WRITE_MODE_A"] = s["WRITE_MODE_B"] = "READ_FIRST" if ecc else d.random.choice(["READ_FIRST", "WRITE_FIRST"])
        s["DOB_REG"], s["RSTREG_PRIORITY_B"] = s["DOA_REG"], s["RSTREG_PRIORITY_A"]
    if extension != "NONE":
        s["DOA_REG"] = s["DOB_REG"] = 0 if extension == "LOWER" else s["DOA_REG"]
    if ecc:
        s |= {"INIT_A": f"{limit}'h0", "INIT_B": f"{limit}'h0", "SRVAL_A": f"{limit}'h0", "SRVAL_B": f"{limit}'h0"}
    else:
        s |= {key: d.value(limit) for key in ("INIT_A", "INIT_B", "SRVAL_A", "SRVAL_B")}
    s |= {f"INIT_0{i}": d.value(256) for i in range(2)} | {"INITP_00": d.value(256)}
    clocks = d.random.choice([("clock", "clock"), ("clock", "slow")])
    if s["RDADDR_COLLISION_HWCONFIG"] == "PERFORMANCE" or mode == "SDP":
        clocks = ("clock", "clock")
        s["IS_CLKBWRCLK_INVERTED"] = s["IS_CLKARDCLK_INVERTED"]
    # Both halves of a cascade must share the top address bit, and other blocks must tie it high.
    address = lambda port: f"{{{top[port] if top else BITS[1]}, {d.state(15)[1:]}"
    half, parity = limit // 9 * 8, limit // 9
    pins = {"CLKARDCLK": clocks[0], "CLKBWRCLK": clocks[1], "ADDRARDADDR": address(0), "ADDRBWRADDR": address(1), "DIADI": d.state(half), "DIBDI": d.state(half),
            "DIPADIP": d.state(parity), "DIPBDIP": d.state(parity), "WEA": d.state(parity), "WEBWE": d.state(parity * 2)}
    if not big:
        pins["ADDRARDADDR"], pins["ADDRBWRADDR"] = d.state(14), d.state(14)
    for pin in "ENARDEN ENBWREN REGCEAREGCE REGCEB RSTRAMARSTRAM RSTRAMB RSTREGARSTREG RSTREGB".split():
        pins[pin] = d.state()
    if mode == "SDP":
        pins["WEA"] = f"{parity}'d0"
    if s.get("EN_ECC_WRITE") == "TRUE":
        pins["WEBWE"] = "8'hff"
    if big:
        pins |= {"INJECTDBITERR": d.state() if ecc else "1'b0", "INJECTSBITERR": d.state() if ecc else "1'b0"}
    pins |= {"DOADO": d.wire(f"{name}_a", half), "DOBDO": d.wire(f"{name}_b", half), "DOPADOP": d.wire(f"{name}_pa", parity), "DOPBDOP": d.wire(f"{name}_pb", parity)}
    if ecc:
        pins |= {"DBITERR": d.wire(f"{name}_double"), "SBITERR": d.wire(f"{name}_single")}
        if s["EN_ECC_READ"] != s["EN_ECC_WRITE"]:
            pins["ECCPARITY"] = d.wire(f"{name}_ecc", 8)
    if extension == "LOWER":
        pins |= {"CASCADEOUTA": d.wire(f"{chain}_ca", 1, False), "CASCADEOUTB": d.wire(f"{chain}_cb", 1, False)}
    elif extension == "UPPER":
        pins |= {"CASCADEINA": f"{chain}_ca", "CASCADEINB": f"{chain}_cb"}
    d.cell(primitive, name, s, pins, {"clocks": "same" if clocks[0] == clocks[1] else "different"})


def fifo(d, name, size):
    big = size == 36
    width = d.random.choice([4, 9, 18, 36] + ([72] if big else []))
    wide = width == (72 if big else 36)
    synchronous = d.random.random() < 0.5
    depth = (32768 if big else 16384) // {4: 4, 9: 8, 18: 16, 36: 32, 72: 64}[width]
    s = {"DATA_WIDTH": width, "FIFO_MODE": f"FIFO{size}_{size * 2}" if wide else f"FIFO{size}", "EN_SYN": "TRUE" if synchronous else "FALSE",
         "DO_REG": d.random.choice([0, 1]) if synchronous else 1, "FIRST_WORD_FALL_THROUGH": "FALSE" if synchronous else d.random.choice(["TRUE", "FALSE"]),
         "ALMOST_EMPTY_OFFSET": f"13'h{d.random.randrange(8, depth - 8):x}", "ALMOST_FULL_OFFSET": f"13'h{d.random.randrange(8, depth - 8):x}"}
    s |= d.pick(**{f"IS_{pin}_INVERTED": BITS for pin in "RDCLK WRCLK RDEN WREN RST RSTREG".split()})
    ecc = big and wide and d.random.random() < 0.6
    if big and wide:
        s |= d.pick(EN_ECC_READ=["TRUE", "FALSE"], EN_ECC_WRITE=["TRUE", "FALSE"]) if ecc else {}
    registered = synchronous and s["DO_REG"] == 1
    if registered and not ecc:
        s |= {"INIT": d.value(size * 2 if big else 36), "SRVAL": d.value(size * 2 if big else 36)}
    if synchronous:
        s["IS_WRCLK_INVERTED"] = s["IS_RDCLK_INVERTED"]
    if not registered:
        s["IS_RSTREG_INVERTED"] = BITS[0]
    data, parity, count = (64, 8, 13) if big else (32, 4, 12)
    pins = {"RDCLK": "clock", "WRCLK": "clock" if synchronous else d.random.choice(["clock", "slow"]), "RDEN": d.state(), "WREN": d.state(), "RST": d.state(),
            "REGCE": d.state() if registered else "1'b1", "RSTREG": d.state() if registered else "1'b0", "DI": d.state(data), "DIP": d.state(parity),
            "DO": d.wire(f"{name}_do", data), "DOP": d.wire(f"{name}_dop", parity), "RDCOUNT": d.wire(f"{name}_rc", count), "WRCOUNT": d.wire(f"{name}_wc", count)}
    for pin in ("EMPTY", "FULL", "ALMOSTEMPTY", "ALMOSTFULL", "RDERR", "WRERR"):
        pins[pin] = d.wire(f"{name}_{pin.lower()}")
    if ecc:
        pins |= {"INJECTDBITERR": d.state(), "INJECTSBITERR": d.state(), "DBITERR": d.wire(f"{name}_double"), "SBITERR": d.wire(f"{name}_single")}
        if s["EN_ECC_READ"] != s["EN_ECC_WRITE"]:
            pins["ECCPARITY"] = d.wire(f"{name}_ecc", 8)
    d.cell("FIFO36E1" if big else "FIFO18E1", name, s, pins)


def ram(d):
    for index in range(14):
        kind = d.random.choice(["ram36", "ram36", "ram18", "ram18", "fifo36", "fifo18", "chain"])
        name = f"{kind}_{index}"
        if kind == "chain":
            top = d.state(), d.state()
            block_ram(d, f"{name}_lower", 36, "LOWER", name, top)
            block_ram(d, f"{name}_upper", 36, "UPPER", name, top)
        elif kind.startswith("ram"):
            block_ram(d, name, int(kind[3:]))
        else:
            fifo(d, name, int(kind[4:]))


def serdes(d, pads):
    """Cascaded pairs over a pin pair, and output serializers looped back to the input side of the same pin."""
    for index, (first, second) in enumerate(pads):
        if not second or d.random.random() < 0.3:
            continue
        kind = d.random.choice(["wide input", "wide output", "loop"])
        width = d.random.choice([10, 14])
        reset, enable = d.state(), d.state()
        place = lambda pad, block: pad["site"].replace("IOB", block)
        port = f"p_{index}"
        notes = {"use": kind}
        direction = {"wide input": "input", "wide output": "output", "loop": "output"}[kind]
        d.ports.append(f"{direction} wire {port}")
        d.pins.append(f"set_property -dict {{PACKAGE_PIN {first['pin']} IOSTANDARD LVCMOS33}} [get_ports {port}]")
        inverted = d.random.choice(BITS)
        if kind == "wide input":
            d.body.append(f"    wire i_{index}, sa_{index}, sb_{index}; IBUF pad_{index} (.I({port}), .O(i_{index}));")
            for role in ("MASTER", "SLAVE"):
                s = {"SERDES_MODE": role, "DATA_RATE": "DDR", "DATA_WIDTH": width, "INTERFACE_TYPE": "NETWORKING", "IOBDELAY": "NONE", "NUM_CE": d.random.choice([1, 2]),
                     "IS_CLK_INVERTED": inverted, "IS_CLKB_INVERTED": BITS[inverted == BITS[0]]}
                pins = {"CLK": "clock", "CLKB": "clock", "CLKDIV": "slow", "RST": reset, "CE1": enable, "CE2": enable, "BITSLIP": d.state(), "CLKDIVP": "1'b0", "DYNCLKSEL": "1'b0",
                        "DYNCLKDIVSEL": "1'b0", "OCLK": "1'b0", "OCLKB": "1'b0", "OFB": "1'b0", "DDLY": "1'b0"}
                if role == "MASTER":
                    pins |= {"D": f"i_{index}", "SHIFTIN1": "1'b0", "SHIFTIN2": "1'b0", "SHIFTOUT1": f"sa_{index}", "SHIFTOUT2": f"sb_{index}"}
                    used = range(1, 9)
                else:
                    pins |= {"D": "1'b0", "SHIFTIN1": f"sa_{index}", "SHIFTIN2": f"sb_{index}"}
                    used = range(3, 9 if width == 14 else 5)
                pins |= {f"Q{i}": d.wire(f"q_{index}_{role.lower()}_{i}") for i in used}
                d.cell("ISERDESE2", f"iserdes_{index}_{role.lower()}", s, pins, notes, place(first if role == "MASTER" else second, "ILOGIC"))
            continue
        d.body.append(f"    wire o_{index}, sa_{index}, sb_{index}, fb_{index}; OBUF pad_{index} (.I(o_{index}), .O({port}));")
        roles = ("MASTER", "SLAVE") if kind == "wide output" else ("MASTER",)
        if kind == "loop":
            width = d.random.choice([4, 6, 8])
        for role in roles:
            s = {"SERDES_MODE": role, "DATA_RATE_OQ": "DDR", "DATA_RATE_TQ": "SDR", "DATA_WIDTH": width, "TRISTATE_WIDTH": 1, "IS_CLK_INVERTED": inverted}
            s |= d.pick(INIT_OQ=BITS, SRVAL_OQ=BITS)
            pins = {"CLK": "clock", "CLKDIV": "slow", "RST": reset, "OCE": enable, "TCE": "1'b0", "TBYTEIN": "1'b0"} | {f"T{i}": "1'b0" for i in range(1, 5)}
            used = range(1, min(width, 8) + 1) if role == "MASTER" else range(3, 9 if width == 14 else 5)
            pins |= {f"D{i}": d.state() if i in used else "1'b0" for i in range(1, 9)}
            if role == "MASTER":
                pins |= {"OQ": f"o_{index}"} | ({"SHIFTIN1": f"sa_{index}", "SHIFTIN2": f"sb_{index}"} if kind == "wide output" else {"SHIFTIN1": "1'b0", "SHIFTIN2": "1'b0", "OFB": f"fb_{index}"})
            else:
                pins |= {"SHIFTIN1": "1'b0", "SHIFTIN2": "1'b0", "SHIFTOUT1": f"sa_{index}", "SHIFTOUT2": f"sb_{index}"}
            d.cell("OSERDESE2", f"oserdes_{index}_{role.lower()}", s, pins, notes, place(first if role == "MASTER" else second, "OLOGIC"))
        if kind == "loop":
            s = {"SERDES_MODE": "MASTER", "DATA_RATE": "DDR", "DATA_WIDTH": width, "INTERFACE_TYPE": "NETWORKING", "IOBDELAY": "NONE", "NUM_CE": 1, "OFB_USED": "TRUE",
                 "IS_CLK_INVERTED": inverted, "IS_CLKB_INVERTED": BITS[inverted == BITS[0]]}
            pins = {"CLK": "clock", "CLKB": "clock", "CLKDIV": "slow", "RST": reset, "CE1": enable, "CE2": "1'b1", "BITSLIP": "1'b0", "CLKDIVP": "1'b0", "DYNCLKSEL": "1'b0",
                    "DYNCLKDIVSEL": "1'b0", "OCLK": "1'b0", "OCLKB": "1'b0", "OFB": f"fb_{index}", "D": "1'b0", "DDLY": "1'b0", "SHIFTIN1": "1'b0", "SHIFTIN2": "1'b0"}
            pins |= {f"Q{i}": d.wire(f"q_{index}_{i}") for i in range(1, width + 1)}
            d.cell("ISERDESE2", f"iserdes_{index}_loop", s, pins, notes, place(first, "ILOGIC"))


def fabric_clocks(d, pads):
    """I/O registers and input serializers whose clocks come from fabric registers instead of clock buffers."""
    for index, pair in enumerate(pads):
        for half, pad in enumerate(pair):
            if not pad or d.random.random() < 0.5:
                continue
            tag, port = f"{index}_{half}", f"p_{index}_{half}"
            kind = d.random.choice(["ODDR", "IDDR", "ISERDESE2"])
            clock = f"clocks[{d.random.randrange(16)}]"
            output = kind[0] == "O"
            d.ports.append(f"{'output' if output else 'input'} wire {port}")
            d.pins.append(f"set_property -dict {{PACKAGE_PIN {pad['pin']} IOSTANDARD LVCMOS33}} [get_ports {port}]")
            inverted = d.random.choice(BITS)
            d.body.append(f"    wire w_{tag}; " + (f"OBUF pad_{tag} (.I(w_{tag}), .O({port}));" if output else f"IBUF pad_{tag} (.I({port}), .O(w_{tag}));"))
            site = pad["site"].replace("IOB", "OLOGIC" if output else "ILOGIC")
            if kind == "ODDR":
                d.cell(kind, f"oddr_{tag}", {"IS_C_INVERTED": inverted, "DDR_CLK_EDGE": "SAME_EDGE"}, {"C": clock, "CE": d.state(), "D1": d.state(), "D2": d.state(), "R": "1'b0", "S": "1'b0", "Q": f"w_{tag}"}, None, site)
            elif kind == "IDDR":
                d.cell(kind, f"iddr_{tag}", {"IS_C_INVERTED": inverted, "DDR_CLK_EDGE": "SAME_EDGE"}, {"C": clock, "CE": d.state(), "D": f"w_{tag}", "R": "1'b0", "S": "1'b0", "Q1": d.wire(f"a_{tag}"), "Q2": d.wire(f"b_{tag}")}, None, site)
            else:
                memory = d.random.random() < 0.5
                pins = {"CLK": clock, "CLKB": clock, "CLKDIV": clock, "RST": d.state(), "CE1": d.state(), "CE2": d.state(), "BITSLIP": "1'b0", "D": f"w_{tag}"}
                pins |= {"OCLK": f"clocks[{d.random.randrange(16)}]"} if memory else {"OCLK": "1'b0", "OCLKB": "1'b0"}
                if memory:
                    pins["OCLKB"] = pins["OCLK"]
                pins |= {f"Q{i}": d.wire(f"q_{tag}_{i}") for i in range(1, 5)}
                second = d.random.choice(BITS)
                d.cell(kind, f"iserdes_{tag}", {"DATA_WIDTH": 4, "INTERFACE_TYPE": "MEMORY" if memory else "NETWORKING", "IS_CLK_INVERTED": inverted, "IS_CLKB_INVERTED": BITS[inverted == BITS[0]],
                                                "IS_OCLK_INVERTED": second, "IS_OCLKB_INVERTED": BITS[second == BITS[0]]}, pins, None, site)
    d.body.insert(0, '    (* DONT_TOUCH = "TRUE" *) reg [15:0] clocks = 0;\n    always @(posedge clock) clocks <= {clocks[14:0], state[190]};')


def clocks(d, pads):
    """Fields without a database row in the clock and configuration columns."""
    columns, rows = BOARDS[d.part]["columns"], BOARDS[d.part]["rows"]
    for kind, table in (("IN_FIFO", IN_SETTINGS), ("OUT_FIFO", OUT_SETTINGS)):
        for x, count in enumerate(columns):
            for y in range(4 * count):
                if d.random.random() < 0.6:
                    settings = {key: value.strip('"') if isinstance(value, str) else value for key, value in table[d.random.choice(list(table))].items()}
                    d.cell(kind, f"{kind.lower()}_{x}_{y}", settings, {"RDCLK": "clock", "WRCLK": "clock", "RDEN": d.state(), "WREN": d.state(), "RESET": d.state()}, None, f"{kind}_X{x}Y{y}")
    sources = [i for i in range(3, 32) if i % 16 and d.random.random() < 0.12]
    d.body.append("    wire [31:0] chain;")
    for i in sorted({j for i in sources for j in (i, i - 1)}):
        d.body.append(f'    (* DONT_TOUCH = "TRUE", LOC = "BUFGCTRL_X0Y{i}" *) BUFG buffer_{i} (.I({f"chain[{i + 1}]" if i + 1 in sources else d.state()}), .O(chain[{i}]));')
        d.body.append(f'    (* DONT_TOUCH = "TRUE" *) FDRE load_{i} (.C(chain[{i}]), .CE(1\'b1), .R(1\'b0), .D(data));')
    for x in (0, 1):
        for row in range(rows):
            if d.random.random() < 0.4:
                d.body.append(f'    wire row_{x}_{row}; (* DONT_TOUCH = "TRUE", LOC = "BUFHCE_X{x}Y{12 * row + d.random.randrange(12)}" *) BUFHCE row_buffer_{x}_{row} (.I({d.state()}), .CE(1\'b1), .O(row_{x}_{row}));')
                d.body.append(f'    (* DONT_TOUCH = "TRUE" *) FDRE row_load_{x}_{row} (.C(row_{x}_{row}), .CE(1\'b1), .R(1\'b0), .D(data));')
    driven = d.random.choice(["GSR", "GTS", "none"])
    pins = {"CLK": "1'b0", "GSR": "1'b0", "GTS": "1'b0", "KEYCLEARB": "1'b1", "PACK": "1'b0", "USRCCLKO": "1'b0", "USRCCLKTS": "1'b1", "USRDONEO": d.state(), "USRDONETS": "1'b1"}
    d.cell("STARTUPE2", "startup", {"PROG_USR": "FALSE"}, pins | ({driven: d.state()} if driven != "none" else {}), {"driven": driven})


FLAG = ["FALSE", "TRUE"]
PERIODS = {"REFCLK_PERIOD": 2.5, "MEMREFCLK_PERIOD": 5.0, "PHASEREFCLK_PERIOD": 5.0}
IN_SOURCES = ["PHASE_REF", "DELAYED_MEM_REF", "DELAYED_PHASE_REF", "DELAYED_REF", "FREQ_REF", "MEM_REF"]
OUT_SOURCES = ["PHASE_REF", "DELAYED_PHASE_REF", "DELAYED_REF", "FREQ_REF"]


def phaser_settings(d, kind):
    """Random legal settings of PHASER_IN, PHASER_OUT, PHASER_IN_PHY, PHASER_OUT_PHY or PHY_CONTROL."""
    number = lambda stop: d.random.randrange(stop)
    if kind == "PHY_CONTROL":
        s = {key: number(64) for key in ["CMD_OFFSET", "EVENTS_DELAY", "FOUR_WINDOW_CLOCKS", *(f"{a}_{b}_{i}" for a in ("RD", "WR") for b in ("CMD_OFFSET", "DURATION") for i in range(4))]}
        s |= {"AO_TOGGLE": number(16), "AO_WRLVL_EN": d.value(4), "CLK_RATIO": d.random.choice([1, 2, 4, 8])} | {f"{key}_DURATION": number(8) for key in ("CO", "DI", "DO")}
        return s | d.pick(**{key: FLAG for key in ["BURST_MODE", "DISABLE_SEQ_MATCH", "MULTI_REGION", "PHY_COUNT_ENABLE", "SYNC_MODE", *(f"DATA_CTL_{i}_N" for i in "ABCD")]})
    s = PERIODS | {"CLKOUT_DIV": d.random.randrange(2, 17), "FINE_DELAY": number(64)} | d.pick(IS_RST_INVERTED=BITS, SYNC_IN_DIV_RST=FLAG)
    if kind.startswith("PHASER_IN"):
        s |= {"SEL_CLK_OFFSET": number(8)} | d.pick(DQS_BIAS_MODE=FLAG, FREQ_REF_DIV=["NONE", "DIV2"], OUTPUT_CLK_SRC=IN_SOURCES)
        return s | (d.pick(BURST_MODE=FLAG, DQS_AUTO_RECAL=BITS, WR_CYCLES=FLAG) | {"DQS_FIND_PATTERN": d.value(3)} if kind.endswith("PHY") else d.pick(EN_ISERDES_RST=FLAG))
    s |= {"COARSE_DELAY": number(64), "OCLK_DELAY": number(64), "PO": d.value(3)} | d.pick(COARSE_BYPASS=FLAG, OCLKDELAY_INV=FLAG, OUTPUT_CLK_SRC=OUT_SOURCES)
    return s | (d.pick(DATA_CTL_N=FLAG, DATA_RD_CYCLES=FLAG) if kind.endswith("PHY") else d.pick(EN_OSERDES_RST=FLAG))


def phy_region(d, x, y, memory, settings, pads=None, buffers=(), master=None):
    """PHASER_REF, phasers and FIFOs of one CMT clock region, with PHY_CONTROL and the PHY primitives when memory is set.

    buffers are the BUFMR outputs of this clock region and the ones above and below, for the phaser strobe inputs.
    master is the clock region whose PHY_CONTROL leads this one, as in a memory interface over several banks.
    With pads (byte lane to pads of this clock region), blocks are left out at random and the lanes drive memory-mode I/O logic.
    """
    keep = lambda chance: pads is None or d.random.random() < chance
    tag, place = f"{x}_{y}", f"X{x}Y{y}"
    w = lambda name: f"{name}_{tag}"
    d.body.append(f"""    wire {w("back")}, {w("freq")}, {w("mem")}, {w("sync")}, {w("pll")}, {w("ref")};""")
    # Outputs 0 to 3 of either clock manager reach the four reference clock lines of the phasers.
    manager = "PLLE2_ADV" if pads is None else d.random.choice(["PLLE2_ADV", "MMCME2_ADV"])
    outputs = [0, 1, 2] if pads is None else d.random.sample(range(4), 3)
    scale, suffix = (1, "") if manager == "PLLE2_ADV" else (2, "_F")
    options = [f".CLKFBOUT_MULT{suffix}({32 // scale})"]
    for output, divide in zip(outputs, (4, 8, 64)):
        options.append(f".CLKOUT{output}_DIVIDE{suffix if output == 0 else ''}({divide // scale})" + (f", .CLKOUT{output}_DUTY_CYCLE(0.0625)" if divide == 64 else ""))
    drives = ", ".join(f".CLKOUT{output}({w(net)})" for output, net in zip(outputs, ("freq", "mem", "sync")))
    extra = ", .PSCLK(1'b0), .PSEN(1'b0), .PSINCDEC(1'b0)" if scale == 2 else ""
    d.body.append(f"""    (* DONT_TOUCH = "TRUE", LOC = "{manager}_{place}" *) {manager} #(.CLKIN1_PERIOD(20.0), {", ".join(options)}) {w("pll_cell")} (.CLKIN1(clock), .CLKIN2(1'b0), .CLKINSEL(1'b1),
        .CLKFBIN({w("back")}), .CLKFBOUT({w("back")}), {drives}, .LOCKED({w("pll")}), .RST(1'b0), .PWRDWN(1'b0), .DADDR(7'd0), .DI(16'd0), .DCLK(1'b0), .DEN(1'b0), .DWE(1'b0){extra});""")
    d.outputs.append(w("pll"))
    if memory or keep(0.6):
        d.outputs.append(w("ref"))
        d.cell("PHASER_REF", w("phaser_ref"), settings.get("PHASER_REF", {}), {"CLKIN": w("freq"), "PWRDWN": d.state(), "RST": d.state(), "LOCKED": w("ref")}, None, f"PHASER_REF_{place}")
    if memory:
        d.body.insert(0, f"    wire {w('empty')};")
        for name, width in (("in_pending", 4), ("out_pending", 4), ("calibrate", 2), ("ranks", 8)):
            d.wire(w(name), width, False)
        ranks = {f"INRANK{letter}": f"{w('ranks')}[{2 * i + 1}:{2 * i}]" for i, letter in enumerate("ABCD")}
        d.cell("PHY_CONTROL", w("phy_control"), settings["PHY_CONTROL"](), {"MEMREFCLK": w("mem"), "SYNCIN": w("sync"), "PHYCLK": "clock", "PLLLOCK": w("pll"), "REFDLLLOCK": w("ref"), "RESET": d.state(),
            "PHYCTLMSTREMPTY": w("empty") if master is None else f"empty_{x}_{master}", "PHYCTLWRENABLE": d.state(), "READCALIBENABLE": d.state(), "WRITECALIBENABLE": d.state(), "PHYCTLWD": d.state(32), "INBURSTPENDING": w("in_pending"),
            "OUTBURSTPENDING": w("out_pending"), "PCENABLECALIB": w("calibrate"), "AUXOUTPUT": d.wire(w("aux"), 4), "PHYCTLREADY": d.wire(w("ready")), "PHYCTLFULL": d.wire(w("full")),
            "PHYCTLALMOSTFULL": d.wire(w("almost")), "PHYCTLEMPTY": w("empty")} | ranks, None, f"PHY_CONTROL_{place}")
    end = "_PHY" if memory else ""
    for lane in range(4):
        site, name = f"X{x}Y{4 * y + lane}", f"{tag}_{lane}"
        present = {kind for kind in ("PHASER_IN", "PHASER_OUT") if keep(0.8)}
        outputs, strobe = {}, None
        if pads and len(present) == 2 and d.random.random() < 0.7:
            outputs, strobe = memory_lane(d, name, pads.get(lane, []), memory)
        common = {"FREQREFCLK": w("freq"), "MEMREFCLK": w("mem"), "SYNCIN": w("sync"), "SYSCLK": "clock"}
        controls = ["COUNTERLOADEN", "COUNTERREADEN", "FINEENABLE", "FINEINC", "RST"] + ([] if memory else ["DIVIDERST", "EDGEADV"])
        for kind in ("PHASER_IN", "PHASER_OUT"):
            incoming = kind == "PHASER_IN"
            if kind not in present:
                continue
            pins = common | {pin: d.state() for pin in controls + ([] if incoming else ["COARSEENABLE", "COARSEINC", "SELFINEOCLKDELAY"])}
            pins |= {"COUNTERLOADVAL": d.state(6 if incoming else 9), "COUNTERREADVAL": d.wire(f"{kind.lower()}_read_{name}", 6 if incoming else 9), "FINEOVERFLOW": d.wire(f"{kind.lower()}_over_{name}")}
            slow, enable = d.wire(f"{kind.lower()}_slow_{name}", 1, False), d.wire(f"{kind.lower()}_enable_{name}", 1, False)
            pins["ICLKDIV" if incoming else "OCLKDIV"] = slow
            pins |= outputs.get(kind, {}) | ({"PHASEREFCLK": strobe} if incoming and strobe else {"PHASEREFCLK": d.random.choice(buffers)} if buffers and not memory and d.random.random() < 0.8 else {})  # not legal for the PHY variants
            if memory:
                pins |= {"ENCALIBPHY": w("calibrate"), "BURSTPENDINGPHY": f"{w('in_pending' if incoming else 'out_pending')}[{lane}]", "WRENABLE" if incoming else "RDENABLE": enable}
                if incoming:
                    pins |= {"RANKSELPHY": f"{w('ranks')}[{2 * lane + 1}:{2 * lane}]", "RSTDQSFIND": d.state(), "DQSFOUND": d.wire(f"found_{name}"), "PHASELOCKED": d.wire(f"locked_{name}")}
            elif incoming:
                pins["RANKSEL"] = d.state(2)
            d.cell(kind + end, f"{kind.lower()}_{name}", settings[kind + end](), pins, None, f"{kind}_PHY_{site}")
            if not keep(0.8):
                continue
            fifo_kind = "IN_FIFO" if incoming else "OUT_FIFO"
            choice = d.random.choice(list((table := IN_SETTINGS if incoming else OUT_SETTINGS)))
            options = {key: value.strip('"') if isinstance(value, str) else value for key, value in table[choice].items()}
            # The FIFO side next to the pads runs from the phaser.
            pins = {"WRCLK": slow, "RDCLK": "clock", "WREN": enable if memory else d.state(), "RDEN": d.state()} if incoming else {"RDCLK": slow, "WRCLK": "clock", "RDEN": enable if memory else d.state(), "WREN": d.state()}
            d.cell(fifo_kind, f"{fifo_kind.lower()}_{name}", options, pins | {"RESET": d.state()}, None, f"{fifo_kind}_{site}")


def memory_lane(d, name, pads, memory):
    """Memory-mode serializers on the pads of one byte lane. Returns the phaser outputs they use and the strobe net."""
    clocks = {key: f"{key}_{name}" for key in ("iclk", "oclk", "delayed", "irst", "orst")}
    for net in clocks.values():
        d.body.append(f"    wire {net};")
    used, strobe, group = {"PHASER_IN": {}, "PHASER_OUT": {}}, None, None
    slow_in, slow_out = f"phaser_in_slow_{name}", f"phaser_out_slow_{name}"
    # The delayed output clock reaches only the output register of the strobe pin, and the TBYTE source sits beside it.
    row = lambda pad: int(pad["site"].rsplit("Y", 1)[1]) % 50 % 12
    kinds = {pad["site"]: d.random.choice(["strobe", "strobe", "delayed", "input"] if row(pad) == 8 else ["input", "none"] if row(pad) == 7 else ["input", "output", "output", "none"]) for pad in pads}
    x, y, lane = map(int, name.split("_"))
    if "output" in kinds.values() and kinds.get(f"IOB_X{x}Y{50 * y + 12 * lane + 7}") != "input" and d.random.random() < 0.7:
        group = f"group_{name}"
        d.body.append(f"    wire {group};")
        settings = {"DATA_RATE_OQ": "DDR", "DATA_RATE_TQ": "DDR", "DATA_WIDTH": 4, "TRISTATE_WIDTH": 4, "TBYTE_CTL": "TRUE", "TBYTE_SRC": "TRUE", "SERDES_MODE": "MASTER"}
        pins = {"CLK": clocks["oclk"], "CLKDIV": slow_out, "RST": clocks["orst"], "OCE": "1'b1", "TCE": "1'b1", "TBYTEOUT": group} | {f"T{i}": d.state() for i in range(1, 5)}
        d.cell("OSERDESE2", f"tbyte_{name}", settings, pins, None, f"OLOGIC_X{x}Y{50 * y + 12 * lane + 7}")
    for pad in pads:
        place = pad["site"].split("_")[1]
        tag = f"{name}_{place.split('Y')[1]}"
        kind = kinds[pad["site"]]
        if kind == "none":
            continue
        d.ports.append(f"{'input' if kind in ('strobe', 'input') else 'output'} wire m_{tag}")
        d.pins.append(f"set_property -dict {{PACKAGE_PIN {pad['pin']} IOSTANDARD LVCMOS33}} [get_ports m_{tag}]")
        if kind == "strobe":
            strobe = f"strobe_{name}"
            d.body.append(f"    wire {strobe}; IBUF pad_{tag} (.I(m_{tag}), .O({strobe}));")
        elif kind == "input":
            mode = d.random.choice(["MEMORY", "MEMORY_DDR3", "MEMORY_QDR"])
            d.body.append(f"    wire mi_{tag}; IBUF pad_{tag} (.I(m_{tag}), .O(mi_{tag}));")
            settings = {"DATA_RATE": "DDR", "DATA_WIDTH": 4, "INTERFACE_TYPE": mode, "NUM_CE": d.random.choice([1, 2]), "IOBDELAY": "NONE", "SERDES_MODE": "MASTER", "IS_CLKB_INVERTED": BITS[1], "IS_OCLKB_INVERTED": BITS[1], "IS_CLKDIVP_INVERTED": d.random.choice(BITS)}
            pins = {"CLK": clocks["iclk"], "CLKB": clocks["iclk"], "CLKDIV": "1'b0", "CLKDIVP": slow_in, "OCLK": clocks["oclk"], "OCLKB": clocks["oclk"], "RST": clocks["irst"], "CE1": "1'b1", "CE2": "1'b1", "BITSLIP": "1'b0",
                    "D": f"mi_{tag}"} | {f"Q{i}": d.wire(f"mq_{tag}_{i}") for i in range(1, 5)}
            # Either input clock may also come from a global buffer instead.
            source = d.random.choice(["phaser", "phaser", "sample", "divided"])
            if source == "sample":
                pins |= {"CLK": "clock", "CLKB": "clock"}
            elif source == "divided":
                pins |= {"CLKDIVP": "1'b0"}
            if source != "sample":
                used["PHASER_IN"] |= {"ICLK": clocks["iclk"]}
            used["PHASER_IN"] |= {"ISERDESRST": clocks["irst"]}
            used["PHASER_OUT"] |= {"OCLK": clocks["oclk"]}
            d.cell("ISERDESE2", f"iserdes_{tag}", settings, pins, {"clocks": source}, f"ILOGIC_{place}")
        elif kind == "output":
            d.body.append(f"    wire mo_{tag}, mt_{tag}; OBUFT pad_{tag} (.I(mo_{tag}), .T(mt_{tag}), .O(m_{tag}));")
            settings = {"DATA_RATE_OQ": "DDR", "DATA_RATE_TQ": "DDR" if group else "BUF", "DATA_WIDTH": 4, "TRISTATE_WIDTH": 4 if group else 1, "SERDES_MODE": "MASTER"} | ({"TBYTE_CTL": "TRUE", "TBYTE_SRC": "FALSE"} if group else {})
            settings |= d.pick(INIT_OQ=BITS, SRVAL_OQ=BITS, INIT_TQ=BITS, SRVAL_TQ=BITS)
            pins = {"CLK": clocks["oclk"], "CLKDIV": slow_out, "RST": clocks["orst"], "OCE": "1'b1", "TCE": "1'b1", "OQ": f"mo_{tag}", "TQ": f"mt_{tag}", "TBYTEIN": group or "1'b0"}
            pins |= {f"D{i}": d.state() for i in range(1, 5)} | {f"T{i}": d.state() if group or i == 1 else "1'b0" for i in range(1, 5)}
            used["PHASER_OUT"] |= {"OCLK": clocks["oclk"], "OSERDESRST": clocks["orst"]}
            d.cell("OSERDESE2", f"oserdes_{tag}", settings, pins, None, f"OLOGIC_{place}")
        else:
            d.body.append(f"    wire mo_{tag}; OBUF pad_{tag} (.I(mo_{tag}), .O(m_{tag}));")
            used["PHASER_OUT"] |= {"OCLKDELAYED": clocks["delayed"]}
            d.cell("ODDR", f"oddr_{tag}", {"DDR_CLK_EDGE": "SAME_EDGE"}, {"C": clocks["delayed"], "CE": "1'b1", "D1": d.state(), "D2": d.state(), "R": "1'b0", "S": "1'b0", "Q": f"mo_{tag}"}, None, f"OLOGIC_{place}")
    if group:
        used["PHASER_OUT"] |= {"OCLK": clocks["oclk"], "OSERDESRST": clocks["orst"]}
    return used, strobe


def leaders(d, regions):
    """Split the rows of a column that use PHY_CONTROL into runs, which can pass over one row without, and pick the leading one of each run."""
    result, run = {}, []
    for y in [*sorted(regions), None]:
        if run and (y is None or y > run[-1] + 2 or d.random.random() < 0.4):
            master = d.random.choice(run)
            result |= {member: master for member in run}
            run = []
        run.append(y)
    return result


def sync(d, pads):
    """PHY_CONTROL blocks that follow one in a neighbouring clock region, over the backbone of PHYCTLMSTREMPTY."""
    for x, count in enumerate(BOARDS[d.part]["columns"]):
        for y, master in leaders(d, [y for y in range(count) if d.random.random() < 0.85]).items():
            phy_region(d, x, y, True, {kind: (lambda kind=kind: phaser_settings(d, kind)) for kind in ("PHASER_IN_PHY", "PHASER_OUT_PHY", "PHY_CONTROL")}, master=master)


def phy(d, pads, random_settings=True):
    """Memory interface blocks: every CMT clock region gets either the PHY primitives or the plain phasers."""
    lanes = {}
    for pad in (pad for pair in pads for pad in pair if pad):
        x, y = map(int, re.fullmatch(r"IOB_X(\d+)Y(\d+)", pad["site"]).groups())
        if y % 50 not in (0, 49):
            lanes.setdefault((x, y // 50), {}).setdefault((y % 50 - 1) // 12, []).append(pad)
    buffers, cells = {}, {}
    for x, count in enumerate(BOARDS[d.part]["columns"]):
        for index in range(2 * count if random_settings else 0):
            if d.random.random() < 0.7:
                net = f"strobe_buffer_{x}_{index}"
                buffers.setdefault((x, index // 2), []).append(net)
                d.body.append(f"    wire {net};")
                cells[net] = (f'    (* DONT_TOUCH = "TRUE", LOC = "BUFMRCE_X{x}Y{index}" *) BUFMRCE {net}_cell (.I({d.state()}), .CE(1\'b1), .O({net}));')
    for x, count in enumerate(BOARDS[d.part]["columns"]):
        memory = [y for y in range(count) if (d.random.random() < 0.6 if random_settings else (x + y) % 2 == 0)]
        lead = leaders(d, memory) if random_settings else {}
        for y in range(count):
            near = [net for row in (y - 1, y, y + 1) for net in buffers.get((x, row), [])]
            settings = {}
            for kind in ("PHASER_IN", "PHASER_OUT", "PHASER_IN_PHY", "PHASER_OUT_PHY", "PHY_CONTROL"):
                settings[kind] = (lambda kind=kind: phaser_settings(d, kind)) if random_settings else (lambda kind=kind: PERIODS if kind != "PHY_CONTROL" else {})
            settings["PHASER_REF"] = d.pick(IS_RST_INVERTED=BITS, IS_PWRDWN_INVERTED=BITS) if random_settings else {}
            phy_region(d, x, y, y in memory, settings, lanes.get((x, y), {}) if random_settings else None, near, lead.get(y))
    d.body += [cell for net, cell in cells.items() if any(f"PHASEREFCLK({net})" in line for line in d.body)]


FAMILIES = {"clocks": clocks, "phy": phy, "sync": sync, "phybase": lambda d, pads: phy(d, pads, False), "fabric": fabric_clocks, "ram": lambda d, pads: ram(d), "serdes": serdes}


def write_design(folder, family, seed, part, package_pins):
    """Write one design and return its choices. package_pins is the text of the part's package_pins.csv."""
    board = BOARDS[part]
    pads = [pair for pair in read_pads(package_pins.splitlines(), ()) if not set(board["ports"].values()) & {pad["pin"] for pad in pair if pad}]
    if family != "io":
        design = Design(f"{family}-{seed}", part)
        FAMILIES[family](design, pads)
        design.write(folder)
        return
    pads = read_pads(package_pins.splitlines(), set(board["ports"].values()))
    sites = [f"X{x}Y{y}" for x, count in enumerate(board["columns"]) for y in range(count)]
    source, pins, choices = generate(seed, pads, seed % 4 == 3, True, board["bank"], sites)
    pins += "".join(f"set_property -dict {{PACKAGE_PIN {pin} IOSTANDARD LVCMOS33}} [get_ports {port}]\n" for port, pin in board["ports"].items())
    folder.mkdir()
    (folder / "probe.v").write_text(source)
    (folder / "pins.xdc").write_text(pins + "create_clock -period 20 [get_ports clk]\n")
    (folder / "choices.json").write_text(json.dumps(choices, indent=1) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=Path)
    parser.add_argument("--part", default="xc7a35tcpg236-1", choices=BOARDS)
    parser.add_argument("--package-pins", type=Path, required=True)
    parser.add_argument("--family", choices=[*FAMILIES, "io"], required=True)
    parser.add_argument("--seeds", type=int, nargs="+", required=True)
    args = parser.parse_args()
    args.run.mkdir(exist_ok=True)
    for seed in args.seeds:
        write_design(args.run / f"{args.family}-{seed}", args.family, seed, args.part, args.package_pins.read_text())


if __name__ == "__main__":
    main()
