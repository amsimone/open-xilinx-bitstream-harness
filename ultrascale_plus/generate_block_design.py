#!/usr/bin/env python3
"""Write a design with many DSP, UltraRAM and block RAM cells, each with its own random settings:
<seed> <output folder> <DSP cells> <UltraRAM cells> <block RAM cells>

All inputs come from 64 shared registers and most outputs stay open, so routing is easy and hundreds of cells fit. That gives enough
independent samples to find the positions of every setting (see solve_settings.py).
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


def main():
    seed, folder, counts = sys.argv[1], Path(sys.argv[2]), [int(count) for count in sys.argv[3:6]]
    blocks = Blocks(seed)
    for make, count in zip((blocks.dsp, blocks.ultra, blocks.block_memory), counts):
        for _ in range(count):
            blocks.pool = [f"state[{i}]" for i in range(64)]
            make()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "design.v").write_text(f"""module top ();
  wire main, clock;
  STARTUPE3 startup (.CFGMCLK(main), .GSR(1'b0), .GTS(1'b0), .KEYCLEARB(1'b1), .PACK(1'b0), .USRCCLKO(1'b0), .USRCCLKTS(1'b1), .USRDONEO(1'b1), .USRDONETS(1'b1), .FCSBO(1'b1), .FCSBTS(1'b1), .DO(4'd0), .DTS(4'd15));
  BUFG buffer (.I(main), .O(clock));
  (* DONT_TOUCH = "TRUE" *) reg [63:0] state = 64'h{random.Random(seed).getrandbits(64):x};
  always @(posedge clock) state <= {{state[62:0], state[63] ^ state[62] ^ state[60] ^ state[59]}};
""" + "\n".join(blocks.lines) + "\nendmodule\n")


if __name__ == "__main__":
    main()
