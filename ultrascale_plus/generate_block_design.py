#!/usr/bin/env python3
"""Write a design with many DSP, UltraRAM and block RAM cells, each with its own random settings:
<seed> <output folder> <DSP cells> <UltraRAM cells> <block RAM cells> [chains] [column|ties|clocks]

All inputs come from 64 shared registers and most outputs stay open, so routing is easy and hundreds of cells fit. That gives enough
independent samples to find the positions of every setting (see solve_settings.py).
chains adds that many cascades of four cells for each of DSP48E2, URAM288, RAMB18E2 and RAMB36E2, through port A, port B or both. Half of these cells have one
output bit in use. column fills the UltraRAM column URAM288_X0 with cascades of one to six cells and leaves gaps, so that a cascade
may start and end at any site of a tile. Without it Vivado starts every cascade at the lowest site.
ties connects half of the input pins to constants, bit by bit, or leaves them open. clocks does the
same and also ties a third of the clock pins.
"""

from pathlib import Path
import random
import sys

from generate_design import Group


class Blocks(Group):
    def __init__(self, seed):
        super().__init__(seed, "blocks")
        self.pool = [f"state[{i}]" for i in range(64)]
        self.lines.append("  wire unused = 1'b0;")

    def dsp(self):
        choose, flag = self.random.choice, lambda: self.random.getrandbits(1)
        multiply = choose(["MULTIPLY", "DYNAMIC", "NONE"])
        a, b = choose([0, 1, 2]), choose([0, 1, 2])
        settings = {"AREG": a, "ACASCREG": a if a < 2 else choose([1, 2]), "BREG": b, "BCASCREG": b if b < 2 else choose([1, 2])}
        settings |= {name: flag() for name in ("CREG", "DREG", "ADREG", "PREG", "ALUMODEREG", "CARRYINREG", "CARRYINSELREG", "INMODEREG", "OPMODEREG")} | {"MREG": 0 if multiply == "NONE" else flag()}
        settings |= {"USE_MULT": f'"{multiply}"', "USE_SIMD": self.text("ONE48", "TWO24", "FOUR12") if multiply == "NONE" else '"ONE48"', "USE_WIDEXOR": self.text("FALSE", "TRUE") if multiply == "NONE" else '"FALSE"', "XORSIMD": self.text("XOR12", "XOR24_48_96")}
        settings |= {"PREADDINSEL": self.text("A", "B"), "AMULTSEL": self.text("A", "AD"), "BMULTSEL": self.text("B", "AD")}
        settings |= {"MASK": self.bits(48), "PATTERN": self.bits(48), "RND": self.bits(48), "SEL_MASK": self.text("MASK", "C", "ROUNDING_MODE1", "ROUNDING_MODE2"), "SEL_PATTERN": self.text("PATTERN", "C"),
                     "USE_PATTERN_DETECT": self.text("NO_PATDET", "PATDET"), "AUTORESET_PATDET": self.text("NO_RESET", "RESET_MATCH", "RESET_NOT_MATCH"), "AUTORESET_PRIORITY": self.text("RESET", "CEP")}
        settings |= {"IS_CLK_INVERTED": self.bit(), "IS_ALUMODE_INVERTED": self.bits(4), "IS_OPMODE_INVERTED": self.bits(9), "IS_INMODE_INVERTED": self.bits(5), "IS_CARRYIN_INVERTED": self.bit()}
        settings |= {f"IS_RST{name}_INVERTED": self.bit() for name in ("A", "B", "C", "D", "M", "P", "INMODE", "CTRL", "ALUMODE", "ALLCARRYIN")}
        pins = {"CLK": "clock", "A": self.pick(30), "B": self.pick(18), "C": self.pick(48), "D": self.pick(27), "CARRYIN": self.pick(), "INMODE": self.pick(5), "ALUMODE": self.pick(4), "CARRYINSEL": self.pick(3), "OPMODE": self.pick(9)}
        pins |= {name: self.pick() for name in ("CEA1", "CEA2", "CEB1", "CEB2", "CEC", "CED", "CEAD", "CEM", "CEP", "CEINMODE", "CECTRL", "CEALUMODE", "CECARRYIN", "RSTA", "RSTB", "RSTC", "RSTD", "RSTM", "RSTP", "RSTINMODE", "RSTCTRL", "RSTALUMODE", "RSTALLCARRYIN")}
        self.cell("DSP48E2", settings, pins | {"P": self.wire(48, False)})

    def ultra(self):
        flags = [f"{name}_{side}" for name in ("EN_ECC_RD", "EN_ECC_WR", "IREG_PRE", "OREG", "OREG_ECC", "USE_EXT_CE") for side in "AB"] + ["EN_AUTO_SLEEP_MODE"]
        settings = {name: self.text("FALSE", "TRUE") for name in flags} | {f"BWE_MODE_{side}": self.text("PARITY_INTERLEAVED", "PARITY_INDEPENDENT") for side in "AB"} | {f"RST_MODE_{side}": self.text("SYNC", "ASYNC") for side in "AB"}
        settings |= {f"IS_{name}_INVERTED": self.bit() for name in ("CLK", "EN_A", "EN_B", "RDB_WR_A", "RDB_WR_B", "RST_A", "RST_B")} | {"AUTO_SLEEP_LATENCY": self.random.randint(3, 15), "AVG_CONS_INACTIVE_CYCLES": self.random.choice([10, 100, 1000, 9999, 50000, 100000])}
        pins = {"CLK": "clock", "SLEEP": self.pick()} | {f"{name}_{side}": self.pick() for name in ("EN", "RDB_WR", "RST", "OREG_CE", "OREG_ECC_CE", "INJECT_SBITERR", "INJECT_DBITERR") for side in "AB"}
        pins |= {f"ADDR_{side}": self.pick(23) for side in "AB"} | {f"DIN_{side}": self.pick(72) for side in "AB"} | {f"BWE_{side}": self.pick(9) for side in "AB"} | {f"DOUT_{side}": self.wire(72, False) for side in "AB"}
        self.cell("URAM288_BASE", settings, pins)

    def block_memory(self):
        """Block RAM with a width of its own for each port, or as a simple dual-port memory of 36 or 72 bits."""
        half, choose = self.random.random() < 0.5, self.random.choice
        largest = 36 if half else 72
        names = ("READ_WIDTH_A", "READ_WIDTH_B", "WRITE_WIDTH_A", "WRITE_WIDTH_B")
        if simple := self.random.random() < 0.15:
            widths = dict.fromkeys(names, 0) | {"READ_WIDTH_A": largest, "WRITE_WIDTH_B": largest}
        else:
            widths = {name: choose([0, 1, 2, 4, 9, 18] + ([] if half else [36])) for name in names}
        settings = dict(widths) | {"DOA_REG": self.random.getrandbits(1), "DOB_REG": self.random.getrandbits(1)}
        settings |= {f"WRITE_MODE_{side}": self.text("WRITE_FIRST", "READ_FIRST", "NO_CHANGE") for side in "AB"} | {f"RSTREG_PRIORITY_{side}": self.text("RSTREG", "REGCE") for side in "AB"}
        settings |= {f"{name}_{side}": self.bits(18 if half else 36) for name in ("INIT", "SRVAL") for side in "AB"} | {f"INIT_{i:02X}": self.bits(256) for i in range(0, 64, 9)} | {f"INITP_{i:02X}": self.bits(256) for i in (1, 6)}
        settings |= {f"IS_{pin}_INVERTED": self.bit() for pin in ("CLKARDCLK", "CLKBWRCLK", "ENARDEN", "ENBWREN", "RSTRAMARSTRAM", "RSTRAMB", "RSTREGARSTREG", "RSTREGB")}
        settings |= {name: self.text("FALSE", "TRUE") for name in ("SLEEP_ASYNC", "ENADDRENA", "ENADDRENB", "RDADDRCHANGEA", "RDADDRCHANGEB")} | {"CLOCK_DOMAINS": self.text("COMMON", "INDEPENDENT")}
        if simple and not half:
            settings |= {name: self.text("FALSE", "TRUE") for name in ("EN_ECC_READ", "EN_ECC_WRITE")}
        address, data = (14, 16) if half else (15, 32)
        pins = {"CLKARDCLK": "clock", "CLKBWRCLK": "clock", "ADDRARDADDR": self.pick(address), "ADDRBWRADDR": self.pick(address), "WEA": self.pick(2 if half else 4), "WEBWE": self.pick(4 if half else 8), "DINADIN": self.pick(data), "DINBDIN": self.pick(data)}
        pins |= {"DOUTADOUT": self.wire(data, False), "DOUTBDOUT": self.wire(data, False)} | ({} if half else {"ECCPIPECE": self.pick(), "INJECTSBITERR": self.pick(), "INJECTDBITERR": self.pick()})
        pins |= {name: self.pick() for name in ("ENARDEN", "ENBWREN", "REGCEAREGCE", "REGCEB", "RSTRAMARSTRAM", "RSTRAMB", "RSTREGARSTREG", "RSTREGB", "SLEEP", "ADDRENA", "ADDRENB")}
        self.cell("RAMB18E2" if half else "RAMB36E2", settings, pins)

    def cell(self, kind, settings, pins):
        if getattr(self, "ties", False):
            pins = dict(pins)
            for name, value in list(pins.items()):
                if value.startswith(("state[", "{state[")) and self.random.random() < 0.5:
                    bits = value.strip("{}").split(", ")
                    way = self.random.choice(["open", "0", "1", "mixed"])
                    if way == "open":
                        del pins[name]
                    else:
                        pins[name] = "{" + ", ".join(self.random.choice([bit, "1'b0", "1'b1"]) if way == "mixed" else f"1'b{way}" for bit in bits) + "}"
            for name in [name for name, value in pins.items() if value == "clock" and self.clocks and self.random.random() < 0.33]:
                pins[name] = self.random.choice(["1'b0", "1'b1"])
        super().cell(kind, settings, pins)

    def probe(self, name, width):
        """Use one bit of an output bus in half of the cases, so that a block may have a routed output on one side only."""
        if self.random.random() < 0.5:
            self.lines.append(f"  (* DONT_TOUCH = \"TRUE\" *) FDRE #(.INIT(1'b0)) probe_{name} (.C(clock), .CE(1'b1), .R(1'b0), .D({name}[{self.random.randrange(width)}]), .Q());")

    def draw(self, make):
        """The kind, settings and pins that make would write, without writing the cell."""
        held, self.cell = [], lambda *cell: held.append(cell)
        make()
        del self.cell
        return held[0]

    def chain_dsp(self):
        before = None
        for _ in range(4):
            _, settings, pins = self.draw(self.dsp)
            for port in "AB":
                settings[f"{port}_INPUT"] = '"DIRECT"'
                if before and self.random.random() < 0.6:
                    settings[f"{port}_INPUT"] = '"CASCADE"'
                    pins[f"{port}CIN"] = before[port]
                    del pins[port]
            before = {"A": self.wire(30, False), "B": self.wire(18, False)}
            self.cell("DSP48E2", settings, pins | {f"{port}COUT": wire for port, wire in before.items()})
            self.probe(pins["P"], 48)

    def chain_ultra(self, length=4, first=None):
        """A cascade. first is the row of its lowest site, or None to leave the place to Vivado."""
        buses, before = {"ADDR": 23, "BWE": 9, "DBITERR": 1, "DIN": 72, "DOUT": 72, "EN": 1, "RDACCESS": 1, "RDB_WR": 1, "SBITERR": 1}, None
        sides = self.random.choice(["A", "B", "AB"]) if length > 1 else ""
        for at in range(length):
            order = "FIRST" if at == 0 else "LAST" if at == length - 1 else "MIDDLE"
            _, settings, pins = self.draw(self.ultra)
            for side in "AB":
                settings |= {f"CASCADE_ORDER_{side}": f'"{order if side in sides else "NONE"}"', f"REG_CAS_{side}": self.text("FALSE", "TRUE"), f"SELF_ADDR_{side}": self.bits(11), f"SELF_MASK_{side}": self.bits(11)}
            pins |= {f"CAS_IN_{name}": wire for name, wire in (before or {}).items()}
            if order != "LAST":
                before = {f"{bus}_{side}": self.wire(width, False) for bus, width in buses.items() for side in sides}
                pins |= {f"CAS_OUT_{name}": wire for name, wire in before.items()}
            self.cell("URAM288", settings, pins)
            if first is not None:
                self.places.append(f"set_property LOC URAM288_X0Y{first + at} [get_cells c{self.count}]")
            self.probe(pins[f"DOUT_{self.random.choice('AB')}"], 72)

    def chain_memory(self, wanted):
        before, (width, data, parity) = None, (18, 16, 2) if wanted == "RAMB18E2" else (36, 32, 4)
        sides = self.random.choice(["A", "B", "AB"])
        for order in ("FIRST", "MIDDLE", "MIDDLE", "LAST"):
            kind, settings, pins = self.draw(self.block_memory)
            while kind != wanted or "EN_ECC_READ" in settings:
                kind, settings, pins = self.draw(self.block_memory)
            settings |= {f"{port}_WIDTH_{side}": width for port in ("READ", "WRITE") for side in "AB"} | {f"CASCADE_ORDER_{side}": f'"{order if side in sides else "NONE"}"' for side in "AB"}
            pins |= {f"{name}{side}": self.pick() for name in ("CASDIMUX", "CASDOMUX", "CASDOMUXEN_", "CASOREGIMUX", "CASOREGIMUXEN_") for side in sides}
            pins |= {f"CASDIN{name}": wire for name, wire in (before or {}).items()}
            if order != "LAST":
                before = {f"{name}{side}": self.wire(size, False) for name, size in (("", data), ("P", parity)) for side in sides}
                pins |= {f"CASDOUT{name}": wire for name, wire in before.items()}
            self.cell(kind, settings, pins)
            self.probe(pins["DOUTADOUT"], data)


def main():
    seed, folder, counts = sys.argv[1], Path(sys.argv[2]), [int(count) for count in sys.argv[3:6]]
    blocks = Blocks(seed)
    blocks.ties, blocks.clocks = sys.argv[7:8] in (["ties"], ["clocks"]), sys.argv[7:8] == ["clocks"]
    for make, count in zip((blocks.dsp, blocks.ultra, blocks.block_memory), counts):
        for _ in range(count):
            blocks.pool = [f"state[{i}]" for i in range(64)]
            make()
    for _ in range(int(sys.argv[6]) if len(sys.argv) > 6 else 0):
        blocks.pool = [f"state[{i}]" for i in range(64)]
        blocks.chain_dsp()
        blocks.chain_ultra()
        blocks.chain_memory("RAMB18E2")
        blocks.chain_memory("RAMB36E2")
    blocks.places, row = [], 0
    while len(sys.argv) > 7 and sys.argv[7] == "column" and (row := row + blocks.random.choice([0, 0, 1, 2])) < 96:
        length = min(blocks.random.randint(1, 6), 96 - row)
        blocks.pool = [f"state[{i}]" for i in range(64)]
        blocks.chain_ultra(length, row)
        row += length
    folder.mkdir(parents=True, exist_ok=True)
    if blocks.places:
        (folder / "regions.tcl").write_text("\n".join(blocks.places) + "\n")
    (folder / "design.v").write_text(f"""module top ();
  wire main, clock;
  STARTUPE3 startup (.CFGMCLK(main), .GSR(1'b0), .GTS(1'b0), .KEYCLEARB(1'b1), .PACK(1'b0), .USRCCLKO(1'b0), .USRCCLKTS(1'b1), .USRDONEO(1'b1), .USRDONETS(1'b1), .FCSBO(1'b1), .FCSBTS(1'b1), .DO(4'd0), .DTS(4'd15));
  BUFG buffer (.I(main), .O(clock));
  (* DONT_TOUCH = "TRUE" *) reg [63:0] state = 64'h{random.Random(seed).getrandbits(64):x};
  always @(posedge clock) state <= {{state[62:0], state[63] ^ state[62] ^ state[60] ^ state[59]}};
""" + "\n".join(blocks.lines) + "\nendmodule\n")


if __name__ == "__main__":
    main()
