#!/usr/bin/env python3
"""Write the settings table of a parameter sweep over the phybase design, for hardblock_bit_code_sweep.tcl.

Every case changes one parameter to one value on all cells of one primitive. Integers take each power of two, all ones and,
where few values are legal, every value. Cases are dealt over the given number of shards.
"""

import argparse
import csv
import json
from pathlib import Path

from generate_hard_block_probes import BITS, FLAG, IN_SOURCES, OUT_SOURCES, PERIODS

DELAY = [0, 1, 2, 4, 8, 16, 32, 63]
CONTROL = {key: (0, DELAY) for key in ["CMD_OFFSET", *(f"{a}_{b}_{i}" for a in ("RD", "WR") for b in ("CMD_OFFSET", "DURATION") for i in range(4))]}
CONTROL |= {"EVENTS_DELAY": (63, DELAY), "FOUR_WINDOW_CLOCKS": (63, DELAY), "AO_TOGGLE": (0, range(16)), "AO_WRLVL_EN": ("4'b0000", [f"4'b{i:04b}" for i in range(16)]), "CLK_RATIO": (1, [1, 2, 4, 8])}
CONTROL |= {f"{key}_DURATION": (0, range(8)) for key in ("CO", "DI", "DO")} | {"DISABLE_SEQ_MATCH": ("TRUE", FLAG)}
CONTROL |= {key: ("FALSE", FLAG) for key in ["BURST_MODE", "MULTI_REGION", "PHY_COUNT_ENABLE", "SYNC_MODE", *(f"DATA_CTL_{i}_N" for i in "ABCD")]}
COMMON = {"CLKOUT_DIV": (4, range(2, 17)), "FINE_DELAY": (0, DELAY), "IS_RST_INVERTED": (BITS[0], BITS), "SYNC_IN_DIV_RST": ("FALSE", FLAG)}
COMMON |= {key: (value, [value, value / 2]) for key, value in PERIODS.items()}
IN = COMMON | {"SEL_CLK_OFFSET": (5, range(8)), "DQS_BIAS_MODE": ("FALSE", FLAG), "FREQ_REF_DIV": ("NONE", ["NONE", "DIV2"]), "OUTPUT_CLK_SRC": ("PHASE_REF", IN_SOURCES)}
OUT = COMMON | {"COARSE_DELAY": (0, DELAY), "OCLK_DELAY": (0, DELAY), "PO": ("3'b000", [f"3'b{i:03b}" for i in range(8)]), "COARSE_BYPASS": ("FALSE", FLAG), "OCLKDELAY_INV": ("FALSE", FLAG),
                "OUTPUT_CLK_SRC": ("PHASE_REF", OUT_SOURCES)}
TABLE = {"PHY_CONTROL": CONTROL, "PHASER_REF": {"IS_RST_INVERTED": (BITS[0], BITS), "IS_PWRDWN_INVERTED": (BITS[0], BITS)},
         "PHASER_IN": IN | {"EN_ISERDES_RST": ("FALSE", FLAG)}, "PHASER_OUT": OUT | {"EN_OSERDES_RST": ("FALSE", FLAG)},
         "PHASER_IN_PHY": IN | {"BURST_MODE": ("FALSE", FLAG), "DQS_AUTO_RECAL": (BITS[1], BITS), "WR_CYCLES": ("FALSE", FLAG), "DQS_FIND_PATTERN": ("3'b001", [f"3'b{i:03b}" for i in range(8)])},
         "PHASER_OUT_PHY": OUT | {"DATA_CTL_N": ("FALSE", FLAG), "DATA_RD_CYCLES": ("FALSE", FLAG)}}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("design", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--shards", type=int, default=8)
    args = parser.parse_args()
    cells = {name: choice["primitive"] for name, choice in json.loads((args.design / "choices.json").read_text()).items() if choice["primitive"] in TABLE}
    base = [("base", cell, key, default) for cell, kind in cells.items() for key, (default, _) in TABLE[kind].items()]
    cases = [(kind, key, value) for kind in TABLE if kind in cells.values() for key, (default, values) in TABLE[kind].items() for value in values if value != default]
    args.run.mkdir()
    for shard in range(args.shards):
        (args.run / f"s{shard}").mkdir()
        with (args.run / f"s{shard}" / "settings.tsv").open("w") as stream:
            table = csv.writer(stream, delimiter="\t", lineterminator="\n")
            table.writerow(("case", "cell", "property", "value"))
            table.writerows(base)
            for kind, key, value in cases[shard::args.shards]:
                table.writerows((f"{kind}.{key}.{str(value).replace(chr(39), '_')}", cell, key, value) for cell, found in cells.items() if found == kind)
    print(len(cases), "cases on", len(cells), "cells")


if __name__ == "__main__":
    main()
