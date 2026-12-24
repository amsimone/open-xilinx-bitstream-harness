"""Segment rows that the Project X-Ray database lacks, in its notation, with the rule for when Vivado sets each of them.

CMT_COLUMN is not a Project X-Ray type: add_columns gives every clock region of a CMT column a window of its own, because
the database has no window for IN_FIFO and OUT_FIFO, nor on Zynq for the middle of the column.

ROWS maps a tile type to features and their tokens (minor_bit relative to the tile window). Every row was read from
Vivado bitstreams of this harness. verify_supplement.py checks them on random designs of any 7-series part.
"""

import json
from pathlib import Path
import re

from pad_model import BANK_ROWS
import xc7target

IO_TILES = [f"{side}IOI3{end}" for side in "LR" for end in ("", "_TBYTESRC", "_TBYTETERM")]
# IDDR and ISERDES set 27_70 together with 26_71, a latch sets it alone.
# Tokens for the pin with an even site Y (Y0). The odd pin (Y1) uses (minor ^ 1)_(127 - bit).
# The input delay that gives a register zero hold time is a code of its own for every die.
ZHOLD = {"xc7a35t": "28_82 28_102 28_112 29_119", "xc7a200": "28_82 28_90 28_102 29_119", "xc7z020": "28_82 28_102 29_105 29_119"}
IO = {"ILOGIC_{}.IFF.ZHOLD": ZHOLD[xc7target.PART[:7]], "ILOGIC_{}.IFF.LATCH": "!26_71 27_70", "OLOGIC_{}.OUTFF.FLIP_FLOP": "33_113", "OLOGIC_{}.OUTFF.LATCH": "32_110",
      "OLOGIC_{}.TFF.FLIP_FLOP": "32_68", "OLOGIC_{}.TFF.LATCH": "33_67", "IDELAY_{}.IS_C_INVERTED": "34_88", "ILOGIC_{}.ISERDES.IS_CLKDIV_INVERTED": "26_119", "ILOGIC_{}.ISERDES.IS_CLKDIVP_INVERTED": "27_114"}
# Clocks from the phasers, and the shared tristate bytes of memory interfaces.
IO |= {"IOI_{}.OCLK.PHASER_OCLK": "29_82 30_82", "IOI_{}.OLOGIC_CLKDIV.PHASER_OCLKDIV": "29_110 30_110", "IOI_{}.ILOGIC_CLK.PHASER_ICLK": "29_66 30_66", "IOI_{}.ILOGIC_CLKDIVP.PHASER_ICLKDIV": "28_99",
       "OLOGIC_{}.OSERDES.TBYTE_CTL": "32_80"}
WIDE = {"OLOGIC_{}.OSERDES.DATA_WIDTH.DDR.W10": "!30_121 !30_123 !30_127 !30_95 !31_100 !31_116 !31_120 !31_124 !31_126 30_115 30_99 31_98 33_73",
        "OLOGIC_{}.OSERDES.DATA_WIDTH.DDR.W14": "!30_121 !30_123 !30_127 !30_95 !30_99 !31_116 !31_120 !31_124 !31_126 30_101 31_100 31_98 33_73"}


def mirror(tokens):
    return " ".join(f"{'!' * (t[0] == '!')}{int(t.strip('!').split('_')[0]) ^ 1}_{127 - int(t.split('_')[1])}" for t in tokens.split())


def pair(rows):
    return {name.format(pin): tokens if pin == "Y0" else mirror(tokens) for name, tokens in rows.items() for pin in ("Y0", "Y1")}


FIFO_CODES = {(36, 4): 0, (36, 9): 1, (36, 18): 2, (36, 36): 3, (36, 72): 4, (18, 4): 1, (18, 9): 2, (18, 18): 3, (18, 36): 4}
FIFO = {f"FIFO_DATA_WIDTH_CODE.{code}": " ".join(f"{'' if code >> i & 1 else '!'}27_{172 + i}" for i in range(3)) for code in range(1, 5)}
ROWS = {kind: pair(IO) for kind in IO_TILES}
for kind in ("RIOI3_TBYTESRC", "RIOI3_TBYTETERM"):
    ROWS[kind] |= pair(WIDE)
for side in "LR":
    ROWS[f"{side}IOI3_TBYTESRC"] |= {"IOI_Y0.OCLK.PHASER_OCLK1X_90": "29_84 30_84", "OLOGIC_Y1.OSERDES.TBYTE_SRC": "33_43"}
for side in "LR":
    ROWS[f"BRAM_{side}"] = {f"RAMBFIFO36.{name}": tokens for name, tokens in FIFO.items()}
for kind in ("HCLK_CMT", "HCLK_CMT_L"):
    ROWS[kind] = {"MMCME2_ADV.DWE_USED": "24_173", "PLLE2_ADV.DWE_USED": "25_173"}
# COMPENSATION of the clock managers. ZHOLD takes effect only when the clock comes from a pad without a buffer, and its two-bit delay is a constant
# of the die and the clock region row, Y0 first. None: no clock pad there, not measured.
ZHOLD_DELAY = {"xc7a35t": (1, 1, 2), "xc7z020": (1, 1, 2), "xc7z010": (2, 2), "xc7a100t": (None, 1, 1, 2), "xc7a200t": (2, 1, 3, 3, 1)}
FEEDBACK = {}
for side in "LR":
    ROWS[f"CMT_TOP_{side}_LOWER_B"] = {"MMCME2_ADV.SS_MODE_NOT_DOWN": "29_990", "MMCME2_ADV.COMP.FEEDBACK_SELECTOR": "29_979",
                                       "MMCME2_ADV.COMP.ZHOLD_DELAY[0]": "28_1017", "MMCME2_ADV.COMP.ZHOLD_DELAY[1]": "29_1017"}
    # The static part of a fine phase shift, in 1/56 of a VCO period. All outputs with USE_FINE_PS share it.
    ROWS[f"CMT_TOP_{side}_LOWER_B"] |= {f"MMCME2_ADV.FINE_PS_FRAC[{i}]": token for i, token in enumerate("28_93 29_92 28_92 29_91 28_91 29_90".split())}
    ROWS[f"CMT_TOP_{side}_UPPER_T"] = {"PLLE2_ADV.COMP.FEEDBACK_SELECTOR": "28_76", "PLLE2_ADV.COMP.ZHOLD_DELAY[0]": "29_38", "PLLE2_ADV.COMP.ZHOLD_DELAY[1]": "28_38"}
    # The four lines cross into the next region through switches at the top of the PLL tile and the bottom of the MMCM tile, in either direction.
    for i in range(4):
        ROWS[f"CMT_TOP_{side}_LOWER_B"] |= {f"MMCM_CLK_FREQ_BB_NS{i}.MMCM_CLK_FREQ_BB_REBUF{i}_NS": f"28_{1070 + i} 29_{1065 + i} 29_{1073 + i} 29_{1077 + i}",
                                            f"MMCM_CLK_FREQ_BB_REBUF{i}_NS.MMCM_CLK_FREQ_BB_NS{i}": f"28_{1078 + i} 29_{1065 + i} 29_{1069 + i} 29_{1073 + i}"}
        ROWS[f"CMT_TOP_{side}_UPPER_T"] |= {f"PLL_CLK_FREQ_BB_BUFOUT_NS{i}.PLL_CLK_FREQ_BB{i}_NS": f"28_{10 + i} 28_{14 + i} 28_{18 + i} 29_{21 + i}",
                                            f"PLL_CLK_FREQ_BB{i}_NS.PLL_CLK_FREQ_BB_BUFOUT_NS{i}": f"28_{10 + i} 28_{18 + i} 28_{22 + i} 29_{13 + i}"}
    FEEDBACK |= {f"CMT_TOP_{side}_LOWER_B": (29, 979), f"CMT_TOP_{side}_UPPER_T": (28, 76)}
# BUFMR inputs from the fabric, one tile below on their way.
BUFMR = {'HCLK_CMT_BUFMR_INP0.HCLK_CMT_MUX_CLKINT_0': '26_174 26_188 26_191 29_194', 'HCLK_CMT_BUFMR_INP0.HCLK_CMT_MUX_CLKINT_1': '26_188 27_174 27_191 29_194', 'HCLK_CMT_BUFMR_INP1.HCLK_CMT_MUX_CLKINT_0': '26_174 26_187 27_186 27_189', 'HCLK_CMT_BUFMR_INP1.HCLK_CMT_MUX_CLKINT_1': '26_187 26_190 27_174 27_186'}
for kind in ("HCLK_CMT", "HCLK_CMT_L"):
    ROWS[kind] |= BUFMR
for kind in ("LIOB33", "RIOB33"):
    ROWS[kind] = {"IOB_Y0.XADC_AUXILIARY_INPUT": "38_88", "IOB_Y1.XADC_AUXILIARY_INPUT": "39_39", "DIFF.DQS_BIAS": "38_90 39_37"}
# Transceivers. The reference clock code of a PLL depends on which of its clocks are connected. Upstream mixes the two PLLs.
TRANSCEIVER_FIELDS = json.loads((Path(__file__).resolve().parent / "transceiver_fields.json").read_text())
PLL_CLOCKS = {"GTREFCLK0": "1000", "GTREFCLK1": "0100", "GTREFCLK0_AND_1": "1101", "GTGREFCLK": "1110", "GTGREFCLK_AND_OTHERS": "1111"}
ROWS["GTP_COMMON"] = {f"GTPE2_COMMON.PLL{i}_CLOCKS.{name}": " ".join(f"{'' if bit == '1' else '!'}{28 + n % 2}_{start + n // 2}" for n, bit in enumerate(code))
                      for i, start in enumerate((1438, 1806)) for name, code in PLL_CLOCKS.items()}
ROWS["GTP_COMMON"] |= {"GTPE2_COMMON.IS_GTGREFCLK0_INVERTED": "29_1516", "GTPE2_COMMON.IS_GTGREFCLK1_INVERTED": "28_1514"}
# A divider of 2 sets no bit.
ROWS["GTP_COMMON"] |= {f"GTPE2_COMMON.{name}.{value}": " ".join(("" if value in values else "!") + position for position, values in TRANSCEIVER_FIELDS["GTPE2_COMMON"][name]["positions"].items())
                       for name in ("PLL0_FBDIV", "PLL0_REFCLK_DIV", "PLL1_FBDIV", "PLL1_REFCLK_DIV") for value in (1, 3, 4, 5, 6, 8, 10, 12, 16, 20)}
# Upstream calls this ENABLE_DRP of the common block, but it follows DRPWE of the channels.
ROWS["GTP_COMMON"]["GTPE2_CHANNEL.DRPWE_USED"] = "24_1613 25_1613"
for channel in range(4):
    ROWS[f"GTP_CHANNEL_{channel}"] = {"GTPE2_CHANNEL.RXOUT_DIV.16": "30_385", "GTPE2_CHANNEL.TXOUT_DIV.16": "30_387", "GTPE2_CHANNEL.TX_DRIVE_MODE.PIPEGEN3": "29_200"}
# In the larger parts the transceivers sit beside the configuration column, and their columns lack the 28 interconnect frames.
def middle(token):
    clear, minor, bit = re.fullmatch(r"(!?)(\d+)_(\d+)", token).groups()
    return f"{clear}{int(minor) - (28 if int(minor) >= 28 else 24):02d}_{bit}"


for kind in ("GTP_COMMON", *(f"GTP_CHANNEL_{channel}" for channel in range(4))):
    for side in ("LEFT", "RIGHT"):
        ROWS[f"{kind}_MID_{side}"] = {name: " ".join(map(middle, tokens.split())) for name, tokens in ROWS[kind].items()}
ROWS["PCIE_BOT"] = {"PCIE.DRPWE_USED": "24_1613"}
for kind in ("CLK_BUFG_BOT_R", "CLK_BUFG_TOP_R"):
    ROWS[kind] = {f"CLK_BUFG_R_FBG_OUT{n}.USED": f"26_{16 * n + 14}" for n in range(16)}
for kind in ("CLK_HROW_BOT_R", "CLK_HROW_TOP_R"):
    ROWS[kind] = {f"CLK_HROW_CK_INT_{a}_{b}.USED": f"{26 + 2 * a + b}_287" for a in (0, 1) for b in (0, 1)}
for kind in ("LIOI3_TBYTETERM", "RIOI3", "RIOI3_TBYTETERM"):
    ROWS[kind] |= {"IOI_OCLKM_0.IOI_IMUX31_1": "30_94 31_83 31_93", "IOI_OCLKM_1.IOI_IMUX31_0": "30_34 30_44 31_33"}
# First position of the FIFO with index 0 to 3 in its clock region.
FIFO_START = (0, 768, 1568, 2336)
PHY_FIFO = {"IN_FIFO_{}.IN_USE": "26_542 26_545 26_570 26_573", "IN_FIFO_{}.ARRAY_MODE_4_X_8": "26_516", "IN_FIFO_{}.ALMOST_FULL_VALUE_2": "27_542 27_544",
            "IN_FIFO_{}.ALMOST_EMPTY_VALUE_2": "27_570 27_572", "OUT_FIFO_{}.IN_USE": "26_478 26_481 26_506 26_509", "OUT_FIFO_{}.ARRAY_MODE_8_X_4": "27_452",
            "OUT_FIFO_{}.ALMOST_FULL_VALUE_2": "27_478 27_480", "OUT_FIFO_{}.ALMOST_EMPTY_VALUE_2": "27_506 27_508", "OUT_FIFO_{}.OUTPUT_DISABLE": "26_449"}
ROWS["CMT_COLUMN"] = {name.format(f"Y{i}"): " ".join(f"{t.split('_')[0]}_{int(t.split('_')[1]) + start}" for t in tokens.split())
                      for name, tokens in PHY_FIFO.items() for i, start in enumerate(FIFO_START)}
# Parameters of the phasers and PHY_CONTROL. "integer" fields list one position per bit, least significant first; the others
# give the state of all their positions for each value. Phaser positions count from the first word of a site.
DSP_FIELDS = json.loads((Path(__file__).resolve().parent / "dsp_fields.json").read_text())
PHASER_FIELDS = json.loads((Path(__file__).resolve().parent / "phaser_fields.json").read_text())
PHASER_START = (1088, 1312, 1760, 1984)


def shifted(tokens, start):
    return " ".join(f"{t.split('_')[0]}_{int(t.split('_')[1]) + start}" for t in tokens.split())


def phaser_rows(kind):
    result = {}
    for name, field in PHASER_FIELDS[kind].items():
        if field.get("integer"):
            result |= {f"{name}[{i}]": token for i, token in enumerate(field["bits"])}
        else:
            for value, code in field["codes"].items():
                if "1" in code:
                    result[f"{name}.{value}"] = " ".join("!" * (state == "0") + token for state, token in zip(code, field["bits"]))
    return result


for phaser in ("PHASER_IN", "PHASER_OUT"):
    ROWS["CMT_COLUMN"] |= {f"{phaser}_Y{i}.{name}": shifted(tokens, start) for name, tokens in phaser_rows(phaser).items() for i, start in enumerate(PHASER_START)}
for block in ("PHASER_REF", "PHY_CONTROL"):
    ROWS["CMT_COLUMN"] |= {f"{block}.{name}": tokens for name, tokens in phaser_rows(block).items()}
# Set by every placed phaser, by its PHY variant, by PHASER_REF and by PHY_CONTROL. The FIFO rows route its pad side to the phaser.
PHASER_USE = {"PHASER_OUT_{}.IN_USE": "29_22", "PHASER_OUT_{}.PHY_MODE": "29_29", "PHASER_IN_{}.IN_USE": "28_119 28_120 28_147 29_147", "PHASER_IN_{}.PHY_MODE": "28_152"}
ROWS["CMT_COLUMN"] |= {name.format(f"Y{i}"): shifted(tokens, start) for name, tokens in PHASER_USE.items() for i, start in enumerate(PHASER_START)}
FIFO_ROUTES = {"OUT_FIFO_{}.RDCLK.PHASER": "26_482", "OUT_FIFO_{}.RDEN.PHASER": "27_477", "IN_FIFO_{}.WRCLK.PHASER": "26_546", "IN_FIFO_{}.WREN.PHASER": "27_541"}
ROWS["CMT_COLUMN"] |= {name.format(f"Y{i}"): shifted(tokens, start) for name, tokens in FIFO_ROUTES.items() for i, start in enumerate(FIFO_START)}
# The line that carries PHYCTLMSTREMPTY between the clock regions of a memory interface. Upstream lists its switches as fixed.
for side in "LR":
    ROWS[f"CMT_TOP_{side}_LOWER_B"] |= {"CMT_MMCM_PHYCTRL_SYNC_BB_UP.CMT_MMCM_PHYCTRL_SYNC_BB_DN": "28_1056 28_1063", "CMT_MMCM_PHYCTRL_SYNC_BB_DN.CMT_MMCM_PHYCTRL_SYNC_BB_UP": "28_1056 28_1062"}
    ROWS[f"CMT_TOP_{side}_UPPER_T"] |= {"CMT_PLL_PHYCTRL_SYNC_BB_UP.CMT_PLL_PHYCTRL_SYNC_BB_DN": "28_7 29_6", "CMT_PLL_PHYCTRL_SYNC_BB_DN.CMT_PLL_PHYCTRL_SYNC_BB_UP": "28_6 29_6"}
ROWS["CMT_COLUMN"] |= {"PHY_CONTROL.SYNC_LINE_ACTIVE": "29_1062 28_2368 29_2375", "CMT_PHASER_TOP_SYNC_BB.CMT_PHASERTOP_PHYCTLEMPTY": "28_2376", "PHASER_REF.IN_USE": """
    28_1699 28_1700 29_1700 28_1703 28_1704 29_1704 28_1705 29_1706 28_1708 29_1708 28_1709 29_1709 28_1714 29_1716 28_1718 29_1718 29_1720 29_1722 29_1723 28_1724 29_1724 28_1725
    29_1725 28_1728 29_1728 28_1729 29_1730 28_1731 28_1732 29_1735 28_1736 29_1737 29_1739 28_1740 29_1740 28_1741 29_1741 28_1742 29_1742 28_1743 29_1745 28_1746 28_1749 29_1749
    28_1750 29_1750 28_1751 29_1751 28_1752 28_1754 28_1755 29_1756 29_1757 28_1758 29_1758 28_1759 28_1764 29_1764 29_1765 28_1766 29_1768 29_1769 28_1770 29_1770 28_1771 28_1773
    28_1774"""}
# Four reference clock lines per clock region. Each line is driven by one output of the MMCM or the PLL through a rebuffer,
# and each of the three phaser reference clocks picks a line, or the PLL output with its own number without a set bit.
# Entries are (enable, set for sources 1 and 3, set for sources 2 and 3).
LINES = {"MMCMOUT_CLK_FREQ_BB_REBUFOUT": ("MMCMOUT_CLK_FREQ_BB_REBUFIN", ["29_1058 29_1083 28_1084", "28_1059 29_1084 28_1085", "29_1059 29_1085 28_1086", "28_1060 29_1086 28_1087"]),
         "PLLOUT_CLK_FREQ_BB_REBUFOUT": ("PLLOUT_CLK_FREQ_BB_REBUFIN", ["29_2370 29_2395 28_2396", "28_2371 29_2396 28_2397", "29_2371 29_2397 28_2398", "28_2372 29_2398 28_2399"]),
         "CMT_FREQ_PHASER_REFMUX_": ("CMT_FREQ_BB_PREF_IN", ["29_2372 28_2373 29_2373", "29_2376 28_2377 29_2393", "28_2394 29_2394 28_2395"])}
for target, (origin, codes) in LINES.items():
    for i, (enable, low, high) in enumerate(map(str.split, codes)):
        ROWS["CMT_COLUMN"] |= {f"{target}{i}.{origin}{j}": f"{enable} {'' if j & 1 else '!'}{low} {'' if j & 2 else '!'}{high}" for j in range(4)}
for target, origin, bits in (("MMCMOUT_CLK_FREQ_BB_", "MMCME2_CLKOUT", "29_1011 28_1011 29_1010 28_1010"), ("PLLOUT_CLK_FREQ_BB_", "PLLE2_CLKOUT", "28_2412 29_2412 28_2413 29_2413")):
    ROWS["CMT_COLUMN"] |= {f"{target}{i}.{origin}{i}": token for i, token in enumerate(bits.split())}
ROWS["CMT_COLUMN"] |= {f"FREQ_BB{i}.ACTIVE": token for i, token in enumerate("29_1597 28_1597 29_1596 28_1596".split())}
# Strobe clocks from the BUFMR buffers of the same clock region, the one above or the one below. The first token
# enables the multiplexer. Upstream has 29_123 in a row for RCLK, but it follows the strobe source: it is clear when an input
# phaser takes its strobe straight from a pad, and RCLK plays no part.
for i, start in enumerate(PHASER_START):
    for region, code in (("", "!28_{b} 29_{a}"), ("_ABOVE", "28_{b} !29_{a}"), ("_BELOW", "!28_{b} !29_{a}")):
        for buffer in (0, 1):
            tokens = f"{'' if buffer else '!'}28_{{a}} {code}"
            ROWS["CMT_COLUMN"][f"PHASER_OUT_Y{i}.PHASEREFCLK.PHASERREF{region}{buffer}"] = shifted("29_64 " + tokens.format(a=65, b=66), start)
            ROWS["CMT_COLUMN"][f"PHASER_IN_Y{i}.PHASEREFCLK.PHASERREF{region}{buffer}"] = shifted("29_123 " + tokens.format(a=155, b=156), start)
ROWS["CFG_CENTER_MID"] = {"STARTUP.GSR_OR_GTS_USED": "26_2200 26_2201 27_2199", "ICAP_X0Y0.IN_USE": "26_2205 27_2206 27_2207"}
# A multi-region clock may pass through an input phaser that is not placed, on its way to the clock row.
ROWS["CMT_COLUMN"] |= {f"PHASER_IN_Y{i}.RCLK_ENABLE": shifted("28_120", start) for i, start in enumerate(PHASER_START)}
# Upstream's row for this multiplexer input also asks for 30_10, which belongs to A5FFMUX.IN_B.
for kind in ("CLBLM_L", "CLBLM_R"):
    ROWS.setdefault(kind, {})["SLICEM_X0.DOUTMUX.SHIFT_OUT"] = "!30_51 30_52 !30_56 30_57"
for kind in ("DSP_L", "DSP_R"):
    ROWS.setdefault(kind, {}).update({f"DSP48.DSP_{half}.USE_MULT.NONE": f"26_{85 + 160 * half}" for half in (0, 1)})
ROWS.setdefault("HCLK_IOI3", {}).update(BANK_ROWS)


def parse(tokens):
    parsed = [(t[0] != "!", *map(int, t.strip("!").split("_"))) for t in tokens.split()]
    return [p[1:] for p in parsed if p[0]], [p[1:] for p in parsed if not p[0]]


def add_columns(grid):
    """Add a CMT_COLUMN tile per CMT clock region, holding the sites whose configuration lies in that column."""
    base = {site.split("_", 2)[2]: tile["bits"]["CLB_IO_CLK"]["baseaddr"] for tile in list(grid.values()) for site in tile["sites"] if site.startswith("MMCME2_ADV_")}
    for place, address in base.items():
        x, y = map(int, re.fullmatch(r"X(\d+)Y(\d+)", place).groups())
        sites = {f"{kind}_X{x}Y{4 * y + i}": kind for kind in ("IN_FIFO", "OUT_FIFO", "PHASER_IN_PHY", "PHASER_OUT_PHY") for i in range(4)}
        sites |= {f"{kind}_{place}": kind for kind in ("PHASER_REF", "PHY_CONTROL", "MMCME2_ADV", "PLLE2_ADV")}
        grid[f"CMT_COLUMN_{place}"] = {"type": "CMT_COLUMN", "sites": sites, "bits": {"CLB_IO_CLK": {"baseaddr": address, "offset": 0, "words": 101, "frames": 30}}}


def correct(rows):
    """Two corrections of clock manager rows.

    MMCME2_ADV.IN_USE counts a position of SS_MODE: Vivado clears it for the DOWN modes, even with SS_EN off.
    The rows that select the feedback source count a position that ZHOLD clears. It gets a row of its own in ROWS, COMP.FEEDBACK_SELECTOR.
    """
    for kind in FEEDBACK:
        table = rows.get(kind, {}).get("CLB_IO_CLK", [])
        for index, (name, wanted, clear) in enumerate(table):
            extra = (29, 990) if name == f"{kind}.MMCME2_ADV.IN_USE" else FEEDBACK[kind] if "_CLKFBIN." in name else None
            if extra in wanted:
                table[index] = (name, type(wanted)(position for position in wanted if position != extra), clear)


def extend(rows):
    """Add the supplementary rows to the tables of account_set_positions.tables, after add_columns."""
    correct(rows)
    rows.setdefault("CMT_COLUMN", {})
    for kind, features in ROWS.items():
        if kind in rows:
            rows[kind]["CLB_IO_CLK"] = list(rows[kind].get("CLB_IO_CLK", ())) + [(f"{kind}.{name}", *parse(tokens)) for name, tokens in features.items()]


def borrow(rows, artix):
    """Give the tables of another family the Artix-7 rows they lack. Rows that both have never differ.

    artix is account_set_positions.tables for Artix-7. The Zynq XADC tile has another type name.
    """
    for kind in list(rows):
        source = artix.get({"MONITOR_BOT_PELE1": "MONITOR_BOT"}.get(kind, kind), {})
        for block, features in source.items():
            have = {row[0].split(".", 1)[1]: row for row in rows[kind].get(block, ())}
            for name, wanted, clear in features:
                mine = have.get(name.split(".", 1)[1])
                if mine and (sorted(mine[1]), sorted(mine[2])) != (sorted(wanted), sorted(clear)):
                    raise ValueError(f"{name} differs between the families")
                if not mine:
                    rows[kind].setdefault(block, []).append((name, wanted, clear))


def set_positions(grid, tile, feature):
    """Absolute (frame, bit) positions that a supplementary feature sets in a tile."""
    area = grid[tile]["bits"]["CLB_IO_CLK"]
    alias = area.get("alias")
    kind, shift = (alias["type"], alias["start_offset"] * 32) if alias else (grid[tile]["type"], 0)
    return {(int(area["baseaddr"], 16) + minor, area["offset"] * 32 + bit - shift) for minor, bit in parse(ROWS[kind][feature])[0]}


def cell_features(kind, site, settings):
    """Supplementary features that one placed cell sets in its own tile, given the tile type."""
    primitive, number = settings["primitive"], int(site.rsplit("Y", 1)[1])
    pin = f"Y{number % 2}"
    if primitive in ("FIFO36E1", "FIFO18E1"):
        code = FIFO_CODES[int(primitive[4:6]), settings["DATA_WIDTH"]]
        return [f"RAMBFIFO36.FIFO_DATA_WIDTH_CODE.{code}"] if code else []
    if primitive in ("PHASER_REF", "PHY_CONTROL") or primitive.startswith(("PHASER_IN", "PHASER_OUT")):
        return phaser_features(settings, number)
    if primitive == "ISERDESE2":
        # Only the memory modes use CLKDIVP, and an inverter in front of a clock pin tied to 0 is not stored.
        return [f"ILOGIC_{pin}.ISERDES.IS_{clock}_INVERTED" for clock in ("CLKDIV", "CLKDIVP") if settings.get(f"IS_{clock}_INVERTED") == "1'b1" and settings.get("clocks") != "divided"]
    if primitive == "OSERDESE2" and settings.get("TBYTE_CTL") == "TRUE":
        return [f"OLOGIC_{pin}.OSERDES.TBYTE_CTL"] + ([f"OLOGIC_{pin}.OSERDES.TBYTE_SRC"] if settings["TBYTE_SRC"] == "TRUE" else [])
    if primitive == "OSERDESE2" and settings.get("DATA_RATE_OQ", "DDR") == "DDR" and settings["DATA_WIDTH"] in (10, 14):
        name = f"OLOGIC_{pin}.OSERDES.DATA_WIDTH.DDR.W{settings['DATA_WIDTH']}"
        return [name] if name in ROWS[kind] else []
    if primitive in ("IN_FIFO", "OUT_FIFO"):
        name, default = f"{primitive}_Y{number % 4}", "ARRAY_MODE_4_X_8" if primitive == "IN_FIFO" else "ARRAY_MODE_8_X_4"
        result = ["IN_USE"] + ([default] if settings.get("ARRAY_MODE", default) == default else [])
        result += [f"{key}_2" for key in ("ALMOST_FULL_VALUE", "ALMOST_EMPTY_VALUE") if settings.get(key) == 2]
        return [f"{name}.{field}" for field in result + (["OUTPUT_DISABLE"] if settings.get("OUTPUT_DISABLE") == "TRUE" else [])]
    if primitive == "GTPE2_COMMON":
        result = [f"{field}.{settings.get(field, TRANSCEIVER_FIELDS[primitive][field]['default'])}" for field in ("PLL0_FBDIV", "PLL0_REFCLK_DIV", "PLL1_FBDIV", "PLL1_REFCLK_DIV")]
        result += [field for field in ("IS_GTGREFCLK0_INVERTED", "IS_GTGREFCLK1_INVERTED") if settings.get(field, "0")[-1] == "1"]
        return [f"GTPE2_COMMON.{field}" for field in result if not field.endswith("DIV.2")]
    if primitive == "GTPE2_CHANNEL":
        return [f"GTPE2_CHANNEL.{field}.{value}" for field, value in (("RXOUT_DIV", 16), ("TXOUT_DIV", 16), ("TX_DRIVE_MODE", "PIPEGEN3")) if settings.get(field) == value]
    if primitive == "PCIE_2_1":
        return ["PCIE.DRPWE_USED"] if settings["DRPWE"] == "fabric" else []
    if primitive == "ICAPE2":
        return ["ICAP_X0Y0.IN_USE"] if number == 0 else []
    if primitive == "DSP48E1":
        return [f"DSP48.DSP_{number % 2}.USE_MULT.NONE"] if settings["USE_MULT"] == "NONE" else []
    if primitive == "SRLC32E":
        return ["SLICEM_X0.DOUTMUX.SHIFT_OUT"] if settings.get("shift_out") else []
    if primitive == "STARTUPE2":
        return ["STARTUP.GSR_OR_GTS_USED"] if settings["driven"] != "none" else []
    return []


def dsp_positions(settings, half):
    """All attribute positions of a DSP48E1 and the ones its settings set. half is 0 for the site with even Y."""
    number = lambda value: int(value.split("'")[1][1:], {"h": 16, "b": 2, "d": 10}[value.split("'")[1][0]]) if isinstance(value, str) else int(value)
    owned, wanted = set(), set()
    for name, table in DSP_FIELDS["bits"].items():
        value = number(settings[name])
        if name in ("ADREG", "DREG") and (settings["USE_DPORT"] == "FALSE" or settings["USE_MULT"] == "NONE"):
            value = 0  # the registers of an unused pre-adder are stored as absent
        for bit, token in table.items():
            owned.add(token.strip("!"))
            if (value >> int(bit) & 1) != token.startswith("!"):
                wanted.add(token.strip("!"))
    for name, table in DSP_FIELDS["codes"].items():
        owned |= set(" ".join(table.values()).split())
        wanted |= set(table[str(settings[name])].split())
    for name, token in DSP_FIELDS["cascade"].items():
        owned.add(token)
        if not (settings[name] == 2 and settings[name[0] + "CASCREG"] == 1):
            wanted.add(token)
    # Pins without a tie-off to 0 get a constant 0 as a 1 with the inverter flipped, and an INMODE bit tied to 0 changes the code
    # of a single A or B register. "tied" lists the constant of each pin bit, or None for a net.
    for pin, table in DSP_FIELDS["tied_low"].items():
        for bit, effect in table.items():
            if settings.get("tied", {}).get(pin, [None] * 7)[int(bit)] == 0 and all(settings[name] == value for name, value in effect.get("when", {}).items()):
                wanted = wanted | {effect["set"]} if "set" in effect else wanted ^ {effect["flip"]}
    move = lambda tokens: {f"{t.split('_')[0]}_{int(t.split('_')[1]) + 160 * half}" for t in tokens}
    return move(owned), move(wanted)


def io_features(choice, site):
    """The same for one site of a design by generate_io_logic_probes.py."""
    pin, result = f"Y{int(site.rsplit('Y', 1)[1]) % 2}", []
    if choice["role"] == "clock manager":
        return [f"{site.rsplit('_', 1)[0]}.DWE_USED"] if choice["DWE"] == "fabric" else []
    style = lambda register: "LATCH" if register["type"].startswith("LD") else "FLIP_FLOP"
    if choice.get("input") == "ff":
        if style(choice["register"]) == "LATCH":
            result.append(f"ILOGIC_{pin}.IFF.LATCH")
        elif "IDELAYE2" not in choice:
            result.append(f"ILOGIC_{pin}.IFF.ZHOLD")
    if choice.get("output") == "ff":
        result += [f"OLOGIC_{pin}.{block}.{style(choice[key])}" for key, block in (("o", "OUTFF"), ("t", "TFF")) if key in choice]
    delay = choice.get("IDELAYE2")
    if delay and delay["IS_C_INVERTED"] == "1'b1" and delay["CINVCTRL_SEL"] == "FALSE":
        result.append(f"IDELAY_{pin}.IS_C_INVERTED")
    return result


def phaser_features(settings, number):
    """Supplementary features of one phaser, PHASER_REF or PHY_CONTROL."""
    kind = settings["primitive"]
    block = kind.removesuffix("_PHY") if kind.startswith("PHASER_") else kind
    name = f"{block}_Y{number % 4}" if block in ("PHASER_IN", "PHASER_OUT") else block
    result = ([f"{name}.IN_USE"] if block != "PHY_CONTROL" else []) + ([f"{name}.PHY_MODE"] if kind.endswith("_PHY") else []) + ([f"{name}.RCLK_ENABLE"] if block == "PHASER_IN" else [])
    defaults = PHASER_DEFAULTS[block]
    for field, table in PHASER_FIELDS[block].items():
        default = defaults[field]
        value = settings.get(field, default)
        if table.get("integer"):
            value = int(value.split("'")[1][1:], 16 if "'h" in value else 2) if isinstance(value, str) else value
            result += [f"{name}.{field}[{i}]" for i in range(len(table["bits"])) if value >> i & 1]
        elif "1" in table["codes"][str(value)]:
            result.append(f"{name}.{field}.{value}")
    return result


# Defaults of the fields; an absent setting has this value. Fields that only the PHY variants or only the plain ones have are the same bits off.
PHASER_DEFAULTS = {"PHASER_IN": {"CLKOUT_DIV": 4, "DQS_AUTO_RECAL": "1'b1", "DQS_FIND_PATTERN": "3'b001", "FINE_DELAY": 0, "FREQ_REF_DIV": "NONE", "IS_RST_INVERTED": "1'b0", "OUTPUT_CLK_SRC": "PHASE_REF", "SEL_CLK_OFFSET": 5},
                   "PHASER_OUT": {"CLKOUT_DIV": 4, "COARSE_DELAY": 0, "FINE_DELAY": 0, "IS_RST_INVERTED": "1'b0", "OCLK_DELAY": 0, "OUTPUT_CLK_SRC": "PHASE_REF", "PO": 0},
                   "PHASER_REF": {"IS_PWRDWN_INVERTED": "1'b0", "IS_RST_INVERTED": "1'b0"},
                   "PHY_CONTROL": {"CLK_RATIO": 1, "DISABLE_SEQ_MATCH": "TRUE", "EVENTS_DELAY": 63, "FOUR_WINDOW_CLOCKS": 63}}
for phaser, table in PHASER_DEFAULTS.items():
    for name, field in PHASER_FIELDS[phaser].items():
        table.setdefault(name, 0 if field.get("integer") else "FALSE")


def attribute_positions(primitive, settings):
    """All positions of a transceiver or PCIe block that its attributes own, and those of them that these settings set.

    Vivado ties a clock pin without a net by inverting it once more, except on GTGREFCLK0 and 1.
    """
    owned, wanted = set(), set()
    for name, field in TRANSCEIVER_FIELDS[primitive].items():
        value = settings.get(name, field["default"])
        if isinstance(value, str) and "'" in value:
            digits = value.split("'")[1]
            value = int(digits[1:], {"h": 16, "b": 2, "d": 10}[digits[0]])
        if name.startswith("IS_") and "GTGREFCLK" not in name and name[3:-9] in settings["unconnected"]:
            value ^= 1
        for position, rule in field["positions"].items():
            owned.add(position)
            if isinstance(rule, list):
                present = value in rule
            else:
                offset, bit, inverted = re.fullmatch(r"(?:value([+-]1)? )?bit (\d+)( inverted)?", rule).groups()
                present = bool(value + int(offset or 0) >> int(bit) & 1) != bool(inverted)
            if present:
                wanted.add(position)
    return owned, wanted


def transceiver_features(grid, choices, pips):
    """(tile, feature) pairs that depend on the clocks and ports of the transceivers."""
    result = set()
    commons = [tile for tile, value in grid.items() if value["type"].startswith("GTP_COMMON")]
    for tile in commons:
        if (len(commons) == 1 or f"{tile}/" in pips) and "GTPE2_COMMON" in {s.get("primitive") for s in choices.values()}:
            if any(s.get("primitive") == "GTPE2_CHANNEL" and s["DRPWE"] == "fabric" for s in choices.values()):
                result.add((tile, "GTPE2_CHANNEL.DRPWE_USED"))
            pads = [i for i in (0, 1) if f"->>GTPE2_COMMON_GTREFCLK{i}" in pips]
            for pll in (0, 1):
                fabric = f"->GTPE2_COMMON_GTGREFCLK{pll}" in pips
                name = ("GTGREFCLK_AND_OTHERS" if pads else "GTGREFCLK") if fabric else "GTREFCLK0_AND_1" if len(pads) == 2 else f"GTREFCLK{pads[0]}" if pads else None
                if name:
                    result.add((tile, f"GTPE2_COMMON.PLL{pll}_CLOCKS.{name}"))
    return result


def column_features(grid, pips):
    """(tile, feature) pairs in the CMT columns and I/O tiles that phaser, FIFO and reference clock routes set."""
    result, columns = set(), {}
    for tile, value in grid.items():
        if value["type"] == "CMT_COLUMN":
            columns |= {site: tile for site in value["sites"]}
            columns |= {site.replace("_PHY_X", "_X"): tile for site in value["sites"]}
    letters = {f"PHASER{way}_{letter}": f"PHASER_{way}_Y{i}" for i, letter in enumerate("ABCD") for way in ("IN", "OUT")}
    for tile, source, target in {(m[1], m[2], m[3]) for m in re.finditer(r"\t(\w+)/[^\s.]*\.(\w+?)-+>+(\w+)", pips)}:
        kind = grid[tile]["type"] if tile in grid else ""
        if "IOI3" in kind and source.startswith("IOI_PHASER_TO_IO_"):
            pin = "Y0" if source.endswith("_0") else "Y1"
            if "_SING" in kind:
                pin = "Y0" if grid[tile]["bits"]["CLB_IO_CLK"]["alias"]["start_offset"] else "Y1"
            clock, load = source.removeprefix("IOI_PHASER_TO_IO_").removesuffix("_0"), re.sub(r"[01](_|$)", r"\1", target).removeprefix("IOI_").rstrip("_")
            load = {"OCLK": "OCLK", "OLOGIC_CLKDIV": "OLOGIC_CLKDIV", "ILOGIC_CLK": "ILOGIC_CLK", "ILOGIC_CLKB": "ILOGIC_CLK", "ILOGIC_CLKDIVP": "ILOGIC_CLKDIVP"}.get(load)
            if load:
                result.add((tile, f"IOI_{pin}.{load}.PHASER_{clock}"))
        if not kind.startswith("CMT_"):
            continue
        column = next(columns[site] for site in grid[tile]["sites"] if site in columns)
        if kind.startswith("CMT_FIFO"):
            index = int(next(iter(grid[tile]["sites"])).rsplit("Y", 1)[1]) % 4
            pin = {"CMT_FIFO_L_PHASER_RDCLK": "OUT_FIFO_{}.RDCLK", "CMT_FIFO_L_PHASER_RDENABLE": "OUT_FIFO_{}.RDEN", "CMT_FIFO_L_PHASER_WRCLK": "IN_FIFO_{}.WRCLK", "CMT_FIFO_L_PHASER_WRENABLE": "IN_FIFO_{}.WREN"}.get(source)
            if pin:
                result.add((column, f"{pin.format(f'Y{index}')}.PHASER"))
            continue
        through = re.fullmatch(r"CMT_PHASER_IN_(CA|DB)_RCLK", target)
        if through:
            result.add((column, f"PHASER_IN_Y{('CA', 'DB').index(through[1]) + 2 * ('UPPER' in kind)}.RCLK_ENABLE"))
            continue
        target = re.sub(r"^CMT_PHASERREF_(DOWN_)?PHASER", "PHASER", target)
        origin = re.sub(r"^CMT_PHASER_(UP|DOWN)_|^CMT_(TOP_[LR]|LR)_(UPPER_T|LOWER_B)_|(?<=PLLE2_)ADV_", "", source).replace("MMCM_CLKOUT", "MMCME2_CLKOUT")
        if target in letters:
            result.add((column, f"{letters[target]}.PHASEREFCLK.{origin}"))
        else:
            result.add((column, f"{target}.{origin}"))
    names = ROWS["CMT_COLUMN"]
    return {(tile, feature) for tile, feature in result if not tile.startswith("CMT_COLUMN") or feature in names}


def pip_features(pips):
    """(tile, feature) pairs that routing sets, from the text of reference-pips.tsv."""
    result = {(tile, f"{wire}.USED") for tile, wire in re.findall(r"(CLK_HROW_\w+?_X\d+Y\d+)/\S*\.(CLK_HROW_CK_INT_\d_\d)->>", pips)}
    result |= {(tile, f"{target}.{source}") for tile, source, target in re.findall(r"(HCLK_CMT\w*?_X\d+Y\d+)/\S*\.(HCLK_CMT_MUX_CLKINT_\d)->>(HCLK_CMT_BUFMR_INP\d)", pips)}
    return result | {(tile, f"{wire}.USED") for tile, wire in re.findall(r"(CLK_BUFG_\w+?_X\d+Y\d+)/\S*\.(CLK_BUFG_R_FBG_OUT\d+)->>", pips)}


def backbone_features(grid, pips):
    """(tile, feature) pairs of the four frequency lines that run through a column of clock managers.

    A line has a position of its own in each region it reaches. Vivado prints a switch between two regions the same way for both
    directions, so the direction comes from the region where the net enters the line.
    """
    result, switches, entries, columns = set(), set(), {}, {}
    for tile, value in grid.items():
        if value["type"] == "CMT_COLUMN":
            columns |= {site: tile for site in value["sites"]}
    for net, tile, source, target in re.findall(r"^(\S+)\t(\w+)/[^\s.]*\.(\w+?)<{0,2}-+>+(\w+)$", pips, re.M):
        kind = grid[tile]["type"] if tile in grid else ""
        entry = re.fullmatch(r"HCLK_CMT_FREQ_REF_NS(\d)|(?:MMCM|PLL)_CLK_FREQBB_REBUFOUT(\d)", target)
        if entry:
            entries[net, entry[1] or entry[2]] = int(tile.rsplit("Y", 1)[1])
        if not kind.startswith("CMT_TOP"):
            continue
        for wire in (source, target):
            line = re.fullmatch(r"MMCM_CLK_FREQ_BB_NS(\d)|PLL_CLK_FREQ_BB(\d)_NS|(?:MMCM|PLL)_CLK_FREQBB_REBUFOUT(\d)", wire)
            if line:
                result.add((next(columns[site] for site in grid[tile]["sites"] if site in columns), f"FREQ_BB{line[1] or line[2] or line[3]}.ACTIVE"))
        if re.search(r"FREQ_BB_(REBUF\d_NS|BUFOUT_NS\d)", source + " " + target):
            switches.add((net, tile, *sorted((source, target), key=lambda wire: "BUF" in wire)))
    # PHYCTLMSTREMPTY has a line of its own. It enters where the net leaves PHYCTLEMPTY.
    starts, reached = {}, set()
    for net, tile, source, target in re.findall(r"^(\S+)\t(\w+)/[^\s.]*\.(\w+?)<{0,2}-+>+(\w+)$", pips, re.M):
        if target == "CMT_PHASER_TOP_SYNC_BB":
            starts[net] = int(tile.rsplit("Y", 1)[1])
            # The PHY_CONTROL tile has no configuration in the grid. Its column holds the site.
            result.add((next(columns[site] for site in grid[tile]["sites"] if site.startswith("PHY_CONTROL_")), f"{target}.{source}"))
    for net, tile, source, target in re.findall(r"^(\S+)\t(\w+)/[^\s.]*\.(\w+?)<{0,2}-+>+(\w+)$", pips, re.M):
        if "PHYCTRL_SYNC_BB" in source:
            wire, x, y = source.rsplit("_", 1)[0], *map(int, re.search(r"_X(\d+)Y(\d+)$", tile).groups())
            result.add((tile, f"{wire}_UP.{wire}_DN" if starts[net] < y else f"{wire}_DN.{wire}_UP"))
            reached.add(next(columns[site] for site in grid[tile]["sites"] if site in columns))
        elif source == "CMT_PHASER_TOP_SYNC_BB":
            reached.add(next(columns[site] for site in grid[tile]["sites"] if site.startswith("PHY_CONTROL_")))
    result |= {(column, "PHY_CONTROL.SYNC_LINE_ACTIVE") for column in reached}
    for net, tile, line, other in switches:
        up = entries[net, other.replace("_NS", "")[-1]] < int(tile.rsplit("Y", 1)[1])
        inward = up == (grid[tile]["type"].endswith("LOWER_B"))
        result.add((tile, f"{line}.{other}" if inward else f"{other}.{line}"))
    return result


def compensation_features(grid, choices, used, pips):
    """(tile, feature) pairs that the compensation modes of the clock managers and spread spectrum set, given the sites in use."""
    result, routed = set(), dict(re.findall(r"(CMT_TOP_\w+?_X\d+Y\d+)/\S*?\.(\w+?)-+>+\w*_CLKFBIN\b", pips))
    for tile, value in grid.items():
        for site in value["sites"] if value["type"] in FEEDBACK else ():
            if site not in used or not site.startswith(("MMCME2_ADV_", "PLLE2_ADV_")):
                continue
            settings = choices.get(site, {})
            name = site.rsplit("_", 1)[0]
            hold = settings.get("COMPENSATION") == "ZHOLD" and settings.get("input") in ("pad", "backbone")
            if hold:
                delay = ZHOLD_DELAY[re.match(r"xc7[a-z]\d+t?", xc7target.PART)[0]][int(site.rsplit("Y", 1)[1])]
                result |= {(tile, f"{name}.COMP.ZHOLD_DELAY[{bit}]") for bit in (0, 1) if delay >> bit & 1}
            elif tile in routed and "CLKFBOUT2IN" not in routed[tile]:
                result.add((tile, f"{name}.COMP.FEEDBACK_SELECTOR"))
            if name.startswith("MMCM") and not settings.get("SS_MODE", "CENTER_HIGH").startswith("DOWN"):
                result.add((tile, f"{name}.SS_MODE_NOT_DOWN"))
            for key, value in settings.items():
                if key.endswith("_USE_FINE_PS") and value == "TRUE":
                    output = key.removesuffix("_USE_FINE_PS")
                    divide = settings.get("CLKFBOUT_MULT_F") if output == "CLKFBOUT" else settings.get("CLKOUT0_DIVIDE_F" if output == "CLKOUT0" else f"{output}_DIVIDE", 1)
                    steps = round(settings.get(f"{output}_PHASE", 0.0) * divide / 360 * 56)
                    result |= {(tile, f"{name}.FINE_PS_FRAC[{bit}]") for bit in range(6) if steps % 56 >> bit & 1}
    return result


def mirrored_clocks(kind, tile, pips, half=None):
    """OCLKM follows OCLK, so a fabric clock on OCLK sets both. Only some tile types have the OCLKM row.

    The wires of a tile with a single pin end in _0, whichever half of a pair it is; half is then 0 for site Y0 and 1 for Y1.
    """
    if half is not None:
        name = f"IOI_OCLKM_{half}.IOI_IMUX31_{1 - half}"
        return {(tile, name)} if name in ROWS.get(kind, {}) and re.search(rf"{tile}/\S*IOI_IMUX31_0->>IOI_OCLK_0\b", pips) else set()
    return {(tile, f"IOI_OCLKM_{a}.IOI_IMUX31_{b}") for a, b in ((0, 1), (1, 0))
            if f"IOI_OCLKM_{a}.IOI_IMUX31_{b}" in ROWS.get(kind, {}) and re.search(rf"{tile}/\S*IOI_IMUX31_{b}->>IOI_OCLK_{a}\b", pips)}
