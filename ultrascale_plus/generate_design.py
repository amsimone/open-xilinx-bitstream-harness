#!/usr/bin/env python3
"""Write a random design without pads for an UltraScale+ part: <seed> <grid.json> <output folder> [groups].

STARTUPE3 gives the clock. Each group sits in its own random clock region and mixes LUTs, registers of all kinds, carry
chains, wide multiplexers, LUT memories, shift registers, block RAM, DSP and UltraRAM blocks with random settings.
"""

import json
from pathlib import Path
import random
import sys


class Group:
    """Verilog of one group. Signals come from a pool that every cell adds its outputs to."""

    def __init__(self, seed, index):
        self.random, self.index = random.Random(f"{seed}-{index}"), index
        self.lines, self.pool, self.count = [], [f"seed[{i}]" for i in range(32)], 0

    def pick(self, count=1):
        chosen = [self.random.choice(self.pool[-600:]) for _ in range(count)]
        return chosen[0] if count == 1 else "{" + ", ".join(chosen) + "}"

    def wire(self, width=1, pool=True):
        self.count += 1
        name = f"w{self.count}"
        self.lines.append(f"  wire [{width - 1}:0] {name};")
        if pool:
            self.pool += [f"{name}[{i}]" for i in range(width)]
        return name

    def cell(self, kind, settings, pins):
        self.count += 1
        values = ", ".join(f".{key}({value})" for key, value in settings.items())
        nets = ", ".join(f".{key}({value})" for key, value in pins.items())
        self.lines.append(f"  (* DONT_TOUCH = \"TRUE\" *) {kind} #({values}) c{self.count} ({nets});")

    def bits(self, width):
        return f"{width}'h{self.random.getrandbits(width):x}"

    def bit(self):
        return f"1'b{self.random.getrandbits(1)}"

    def text(self, *choices):
        return f'"{self.random.choice(choices)}"'

    def lut(self):
        size = self.random.choice([1, 2, 3, 4, 5, 6, 6, 6])
        pins = {f"I{i}": self.pick() for i in range(size)}
        if size == 6 and self.random.random() < 0.2:
            self.cell("LUT6_2", {"INIT": self.bits(64)}, pins | {"I5": "1'b1", "O6": self.wire(), "O5": self.wire()})
        else:
            self.cell(f"LUT{size}", {"INIT": self.bits(1 << size)}, pins | {"O": self.wire()})

    def registers(self):
        kind, extra = self.random.choice([("FDRE", "R"), ("FDSE", "S"), ("FDCE", "CLR"), ("FDPE", "PRE"), ("LDCE", "CLR"), ("LDPE", "PRE")] if self.random.random() < 0.3 else [("FDRE", "R"), ("FDSE", "S"), ("FDCE", "CLR"), ("FDPE", "PRE")])
        latch = kind.startswith("L")
        control = {extra: self.random.choice(["1'b0", self.pick()]), "GE" if latch else "CE": self.random.choice(["1'b1", self.pick()]), "G" if latch else "C": "clock"}
        settings = {f"IS_{'G' if latch else 'C'}_INVERTED": self.bit()}
        for _ in range(self.random.choice([1, 4, 8, 16])):
            self.cell(kind, settings | {"INIT": self.bit()}, control | {"D": self.pick(), "Q": self.wire()})

    def carry(self):
        dual = self.random.random() < 0.3
        self.cell("CARRY8", {"CARRY_TYPE": '"DUAL_CY4"' if dual else '"SINGLE_CY8"'}, {"CI": self.random.choice(["1'b0", "1'b1", self.pick()]), "CI_TOP": self.random.choice(["1'b0", self.pick()]) if dual else "1'b0",
                  "DI": self.pick(8), "S": self.pick(8), "O": self.wire(8), "CO": self.wire(8)})

    def wide(self):
        level = self.random.choice([7, 8, 9])
        ends = []
        for _ in range(1 << (level - 6)):
            name = self.wire(pool=False)
            self.cell("LUT6", {"INIT": self.bits(64)}, {f"I{i}": self.pick() for i in range(6)} | {"O": name})
            ends.append(name)
        for step in range(7, level + 1):
            select, following = self.pick(), []
            for a, b in zip(ends[::2], ends[1::2]):
                name = self.wire(pool=step == level)
                self.cell(f"MUXF{step}", {}, {"I0": a, "I1": b, "S": select, "O": name})
                following.append(name)
            ends = following

    def lut_memory(self):
        kind = self.random.choice(["RAM32M", "RAM64M", "RAM64X1D", "RAM32X1S", "RAM64X1S", "RAM128X1S", "RAM256X1S", "RAM32M16", "RAM64M8", "SRL16E", "SRLC32E"])
        clock = {"IS_CLK_INVERTED" if kind.startswith("SRL") else "IS_WCLK_INVERTED": self.bit()}
        if kind in ("SRL16E", "SRLC32E"):
            depth = 4 if kind == "SRL16E" else 5
            address = {f"A{i}": self.pick() for i in range(4)} if depth == 4 else {"A": self.pick(5), "Q31": self.wire()}
            self.cell(kind, clock | {"INIT": self.bits(1 << depth)}, address | {"CE": self.pick(), "CLK": "clock", "D": self.pick(), "Q": self.wire()})
        elif kind[-1] == "S":
            depth = {"RAM32X1S": 5, "RAM64X1S": 6, "RAM128X1S": 7, "RAM256X1S": 8}[kind]
            address = {f"A{i}": self.pick() for i in range(depth)} if depth < 8 else {"A": self.pick(8)}
            if kind == "RAM128X1S":
                address = {f"A{i}": self.pick() for i in range(7)}
            self.cell(kind, clock | {"INIT": self.bits(1 << depth)}, address | {"WCLK": "clock", "WE": self.pick(), "D": self.pick(), "O": self.wire()})
        elif kind == "RAM64X1D":
            self.cell(kind, clock | {"INIT": self.bits(64)}, {f"{p}{i}": self.pick() for p in ("A", "DPRA") for i in range(6)} | {"WCLK": "clock", "WE": self.pick(), "D": self.pick(), "SPO": self.wire(), "DPO": self.wire()})
        else:
            letters = "ABCDEFGH" if kind in ("RAM32M16", "RAM64M8") else "ABCD"
            wide, depth = (2, 5) if "32" in kind else (1, 6)
            pins = {"WCLK": "clock", "WE": self.pick()}
            for letter in letters:
                pins |= {f"ADDR{letter}": self.pick(depth), f"DI{letter}": self.pick(wide) if wide > 1 else self.pick(), f"DO{letter}": self.wire(wide)}
            self.cell(kind, clock | {f"INIT_{letter}": self.bits(64) for letter in letters}, pins)

    def block_memory(self):
        half = self.random.random() < 0.5
        width = self.random.choice([1, 2, 4, 9, 18] + ([] if half else [36]))
        data = {1: 1, 2: 2, 4: 4, 9: 8, 18: 16, 36: 32}[width]
        settings = {f"{port}_WIDTH_{side}": width for port in ("READ", "WRITE") for side in "AB"} | {"DOA_REG": self.random.getrandbits(1), "DOB_REG": self.random.getrandbits(1)}
        settings |= {f"WRITE_MODE_{side}": self.text("WRITE_FIRST", "READ_FIRST", "NO_CHANGE") for side in "AB"} | {f"RSTREG_PRIORITY_{side}": self.text("RSTREG", "REGCE") for side in "AB"}
        settings |= {f"{name}_{side}": self.bits(18 if half else 36) for name in ("INIT", "SRVAL") for side in "AB"} | {f"INIT_{i:02X}": self.bits(256) for i in range(0, 64, 7)} | {f"INITP_{i:02X}": self.bits(256) for i in (0, 5)}
        settings |= {f"IS_{pin}_INVERTED": self.bit() for pin in ("CLKARDCLK", "CLKBWRCLK", "ENARDEN", "ENBWREN", "RSTRAMARSTRAM", "RSTRAMB", "RSTREGARSTREG", "RSTREGB")}
        settings |= {"SLEEP_ASYNC": self.text("FALSE", "TRUE"), "CLOCK_DOMAINS": self.text("COMMON", "INDEPENDENT")}
        address = 14 if half else 15
        pins = {"CLKARDCLK": "clock", "CLKBWRCLK": "clock", "ADDRARDADDR": self.pick(address), "ADDRBWRADDR": self.pick(address), "ENARDEN": self.pick(), "ENBWREN": self.pick(), "WEA": self.pick(2 if half else 4), "WEBWE": self.pick(4 if half else 8),
                "DINADIN": self.pick(data), "DINBDIN": self.pick(data), "DOUTADOUT": self.wire(data), "DOUTBDOUT": self.wire(data), "REGCEAREGCE": self.pick(), "REGCEB": self.pick(), "RSTRAMARSTRAM": self.pick(), "RSTRAMB": self.pick(),
                "RSTREGARSTREG": self.pick(), "RSTREGB": self.pick(), "SLEEP": self.pick(), "ADDRENA": "1'b1", "ADDRENB": "1'b1"} | ({} if half else {"ECCPIPECE": "1'b1"})
        self.cell("RAMB18E2" if half else "RAMB36E2", settings, pins)

    def dsp(self):
        choose, flag = self.random.choice, lambda: self.random.getrandbits(1)
        a, b = choose([0, 1, 2]), choose([0, 1, 2])
        settings = {"AREG": a, "ACASCREG": a if a < 2 else choose([1, 2]), "BREG": b, "BCASCREG": b if b < 2 else choose([1, 2])}
        settings |= {name: flag() for name in ("CREG", "DREG", "ADREG", "MREG", "PREG", "ALUMODEREG", "CARRYINREG", "CARRYINSELREG", "INMODEREG", "OPMODEREG")}
        settings |= {"MASK": self.bits(48), "PATTERN": self.bits(48), "RND": self.bits(48), "XORSIMD": self.text("XOR12", "XOR24_48_96"), "SEL_MASK": self.text("MASK", "C", "ROUNDING_MODE1", "ROUNDING_MODE2"), "SEL_PATTERN": self.text("PATTERN", "C"),
                     "USE_PATTERN_DETECT": self.text("NO_PATDET", "PATDET"), "AUTORESET_PATDET": self.text("NO_RESET", "RESET_MATCH", "RESET_NOT_MATCH"), "AUTORESET_PRIORITY": self.text("RESET", "CEP"), "AMULTSEL": '"A"', "BMULTSEL": '"B"'}
        settings |= {"IS_CLK_INVERTED": self.bit(), "IS_ALUMODE_INVERTED": self.bits(4), "IS_OPMODE_INVERTED": self.bits(9), "IS_INMODE_INVERTED": self.bits(5), "IS_CARRYIN_INVERTED": self.bit()}
        settings |= {f"IS_RST{name}_INVERTED": self.bit() for name in ("A", "B", "C", "D", "M", "P", "INMODE", "CTRL", "ALUMODE", "ALLCARRYIN")}
        pins = {"CLK": "clock", "A": self.pick(30), "B": self.pick(18), "C": self.pick(48), "D": self.pick(27), "CARRYIN": self.pick(), "P": self.wire(48), "INMODE": self.pick(5), "ALUMODE": "4'd0", "CARRYINSEL": "3'd0", "OPMODE": "9'b000110101"}
        pins |= {name: self.pick() for name in ("CEA1", "CEA2", "CEB1", "CEB2", "CEC", "CED", "CEAD", "CEM", "CEP", "CEINMODE", "CECTRL", "CEALUMODE", "CECARRYIN", "RSTA", "RSTB", "RSTC", "RSTD", "RSTM", "RSTP", "RSTINMODE", "RSTCTRL", "RSTALUMODE", "RSTALLCARRYIN")}
        self.cell("DSP48E2", settings, pins)

    def ultra(self):
        settings = {f"{name}_{side}": self.text("FALSE", "TRUE") for name in ("IREG_PRE", "OREG", "OREG_ECC", "USE_EXT_CE") for side in "AB"} | {f"BWE_MODE_{side}": self.text("PARITY_INTERLEAVED", "PARITY_INDEPENDENT") for side in "AB"}
        settings |= {f"RST_MODE_{side}": self.text("SYNC", "ASYNC") for side in "AB"} | {"IS_CLK_INVERTED": self.bit(), "EN_AUTO_SLEEP_MODE": '"FALSE"'}
        pins = {"CLK": "clock", "SLEEP": self.pick()} | {f"{name}_{side}": self.pick() for name in ("EN", "RDB_WR", "RST", "OREG_CE", "OREG_ECC_CE") for side in "AB"}
        pins |= {f"ADDR_{side}": self.pick(23) for side in "AB"} | {f"DIN_{side}": self.pick(72) for side in "AB"} | {f"BWE_{side}": self.pick(9) for side in "AB"} | {f"DOUT_{side}": self.wire(72) for side in "AB"}
        self.cell("URAM288_BASE", settings, pins)


def main():
    seed, grid, folder = sys.argv[1], json.loads(Path(sys.argv[2]).read_text()), Path(sys.argv[3])
    count = int(sys.argv[4]) if len(sys.argv) > 4 else 10
    contents = {}
    for tile in grid.values():
        for kind in tile["sites"].values():
            region = contents.setdefault(tile["clock_region"], {})
            region[kind] = region.get(kind, 0) + 1
    generator = random.Random(f"regions-{seed}")
    whole = sorted(name for name, kinds in contents.items() if name and kinds.get("SLICEL", 0) + kinds.get("SLICEM", 0) > 1000 and kinds.get("SLICEM", 0) > 300)
    regions = generator.sample(whole, min(count, len(whole)))
    modules, instances, commands = [], [], []
    for index, region in enumerate(regions):
        group, has = Group(seed, index), contents[region]
        weights = {group.lut: 60, group.registers: 14, group.carry: 5, group.wide: 4, group.lut_memory: 8}
        if has.get("RAMBFIFO36", 0) + has.get("RAMB36E2", 0) or any(kind.startswith("RAMB") for kind in has):
            weights[group.block_memory] = 2
        if any(kind.startswith("DSP") for kind in has):
            weights[group.dsp] = 1
        for make in generator.choices(list(weights), list(weights.values()), k=700):
            make()
        if any(kind.startswith("URAM") for kind in has):
            for _ in range(2):
                group.ultra()
        group.lines.append(f"  assign out = ^{{{', '.join(group.pool[32:])}}};")
        modules.append(f"module group{index} (input wire clock, input wire [31:0] seed, output wire out);\n" + "\n".join(group.lines) + "\nendmodule\n")
        instances.append(f"  group{index} g{index} (.clock(clock), .seed(state[{index % 32}+:32]), .out(outs[{index}]));")
        commands.append(f"create_pblock p{index}; resize_pblock p{index} -add CLOCKREGION_{region}; add_cells_to_pblock p{index} [get_cells g{index}]")
    top = f"""module top ();
  wire main, clock;
  STARTUPE3 startup (.CFGMCLK(main), .GSR(1'b0), .GTS(1'b0), .KEYCLEARB(1'b1), .PACK(1'b0), .USRCCLKO(1'b0), .USRCCLKTS(1'b1), .USRDONEO(1'b1), .USRDONETS(1'b1), .FCSBO(1'b1), .FCSBTS(1'b1), .DO(4'd0), .DTS(4'd15));
  BUFG buffer (.I(main), .O(clock));
  wire [{len(regions) - 1}:0] outs;
  (* DONT_TOUCH = "TRUE" *) reg [63:0] state = 64'h{generator.getrandbits(64):x};
  always @(posedge clock) state <= {{state[62:0], state[63] ^ state[62] ^ state[60] ^ state[59] ^ (^outs)}};
""" + "\n".join(instances) + "\nendmodule\n"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "design.v").write_text("\n".join(modules) + top)
    (folder / "regions.tcl").write_text("\n".join(commands) + "\n")


if __name__ == "__main__":
    main()
