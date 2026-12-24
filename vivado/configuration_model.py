"""Predict the configuration packets and dedicated frame positions of a 7-series bitstream from Vivado's BITSTREAM options.

packets() returns the packets around the frame data in the form of configuration_packets.packets. frame_changes() returns
the CFG_CENTER_MID, CFG_CENTER_BOT and MONITOR positions that differ from a stream with default options.
"""

RATE = {3: 0, 6: 0x200000, 9: 0x20000, 12: 0x400000, 16: 0x220000, 22: 0x80000, 26: 0x240000, 33: 0x420000, 40: 0x160000, 50: 0x2a0000, 66: 0x300000}
CTL0 = {"CONFIG.CONFIGFALLBACK": ("DISABLE", 10), "CONFIG.OVERTEMPPOWERDOWN": ("ENABLE", 12), "CONFIG.SELECTMAPABORT": ("DISABLE", 9),
        "CONFIG.INITSIGNALSERROR": ("DISABLE", 13), "CONFIG.PERSIST": ("YES", 3)}
SPI = {"1": 0x00b, "2": 0x13b, "4": 0x26b}
# Positions as (frame offset in the configuration column, word, bit): set or cleared by the option value, relative to the default.
PINS = {"CCLKPIN": {"PULLNONE": "1b_69_31"}, "DONEPIN": {"PULLNONE": "1b_64_15"}, "INITPIN": {"PULLNONE": "1b_64_12"}, "PROGPIN": {"PULLNONE": "1a_64_10"},
        "M0PIN": {"PULLNONE": "1a_62_21", "PULLDOWN": "1a_62_21 1b_62_18"}, "M1PIN": {"PULLNONE": "1a_62_26", "PULLDOWN": "1a_62_26 1b_62_23"},
        "M2PIN": {"PULLNONE": "1b_62_31", "PULLDOWN": "1b_62_31 1b_62_28"}, "TCKPIN": {"PULLNONE": "1b_69_27", "PULLDOWN": "1b_69_27 1a_69_25"},
        "TDIPIN": {"PULLNONE": "1a_64_21", "PULLDOWN": "1a_64_21 1b_64_18"}, "TDOPIN": {"PULLNONE": "1b_64_31", "PULLDOWN": "1b_64_31 1b_64_28"},
        "TMSPIN": {"PULLNONE": "1a_64_26", "PULLDOWN": "1a_64_26 1b_64_23"}}
GENERAL = {"DISABLE_JTAG": {"YES": "1a_68_26 1b_68_27 1b_68_28"}}
# The same in the XADC tile, one clock region row above in the same column.
MONITOR = {"JTAG_XADC": {"DISABLE": "1a_60_0 1a_60_1 1b_60_0", "STATUSONLY": "1a_60_3 1b_60_1 1b_60_3"},
           "XADCENHANCEDLINEARITY": {"ON": "1a_59_18"}, "XADCPOWERDOWN": {"ENABLE": "1c_53_18 1d_53_18"}}


def number(text):
    return int(str(text), 16)


def cor0(o, design={}):
    cycle = lambda key, default, names: names.get(o.get(key, default)) if o.get(key, default) in names else int(o.get(key, default)) - 1
    value = 0x02000000 if o.get("STARTUP.DONEPIPE", "YES") == "YES" else 0
    value |= RATE[int(o.get("CONFIG.CONFIGRATE", 3))]
    value |= 0x00800000 if design.get("CAPTUREE2") == "TRUE" else 0
    clock = o.get("CONFIG.EXTMASTERCCLK_EN", "DISABLE")
    if clock != "DISABLE":
        value = value & ~0x7e0000 | 0x04000000 | {"DIV-8": 0, "DIV-4": 1, "DIV-2": 2, "DIV-1": 3}[clock] << 21
    value |= {"CCLK": 0, "USERCLK": 0x8000, "JTAGCLK": 0x10000}[o.get("STARTUP.STARTUPCLK", "CCLK")]
    value |= cycle("STARTUP.DONE_CYCLE", "4", {}) << 12
    value |= {"NOWAIT": 7, "AUTO": 7}.get(o.get("STARTUP.MATCH_CYCLE", "AUTO"), int(o.get("STARTUP.MATCH_CYCLE", "0")) if o.get("STARTUP.MATCH_CYCLE", "AUTO").isdigit() else 0) << 9
    lock = o.get("STARTUP.LCK_CYCLE", "NOWAIT")
    value |= (7 if lock == "NOWAIT" else int(lock)) << 6
    value |= cycle("STARTUP.GTS_CYCLE", "5", {"DONE": 6, "KEEP": 7}) << 3
    return value | cycle("STARTUP.GWE_CYCLE", "6", {"DONE": 6, "KEEP": 7})


def cor1(o):
    page = {"1": 0, "4": 1, "8": 2}[str(o.get("CONFIG.BPI_PAGE_SIZE", 1))]
    return page | (int(o.get("CONFIG.BPI_1ST_READ_CYCLE", 1)) - 1) << 2 | (o.get("READBACK.XADCPARTIALRECONFIG") == "ENABLE") << 31


def bspi(o, mode=""):
    sync = o.get("CONFIG.BPI_SYNC_MODE")
    if sync:
        return {"DISABLE": 0, "TYPE1": 0x0d9cf000, "TYPE2": 0x0a9cf000}[sync]
    width = str(o.get("CONFIG.SPI_BUSWIDTH", mode[4:] if mode.startswith("SPIx") else "NONE"))
    if width == "NONE":
        width = "1" if "CONFIG.SPI_32BIT_ADDR" in o else None
    if width is None:
        return None
    # The low byte is the read command: 0b, 3b and 6b, or 0c, 3c and 6c with 32-bit addresses.
    return SPI[width] + (o.get("CONFIG.SPI_32BIT_ADDR") == "YES")


def control(o, icap=0, design={}):
    """The CTL0 value. A design with FRAME_ECCE2 clears GLUTMASK_B (0x100), and FARSRC = FAR sets 0x80."""
    value = 0x001 if "FRAME_ECCE2" in design else 0x101
    value |= 0x80 if design.get("FRAME_ECCE2") == "FAR" else 0
    if "CONFIG.NEXT_CONFIG_ADDR" in o:
        o = {"CONFIG.CONFIGFALLBACK": "ENABLE"} | o
    for key, (active, bit) in CTL0.items():
        if key == "CONFIG.CONFIGFALLBACK" and o.get(key, "DISABLE") == active or key != "CONFIG.CONFIGFALLBACK" and o.get(key) == active:
            value |= 1 << bit
    level = {"NONE": 0, "LEVEL1": 1, "LEVEL2": 2}[o.get("READBACK.SECURITY", "NONE")]
    return value | level << 4 | icap


def design_registers(choices):
    """What the cells of a design contribute: ONESHOT of CAPTUREE2 and FARSRC of FRAME_ECCE2, when they are there."""
    keys = {"CAPTUREE2": "ONESHOT", "FRAME_ECCE2": "FARSRC"}
    return {s["primitive"]: s[keys[s["primitive"]]] for s in choices.values() if s.get("primitive") in keys}


def packets(o, idcode, icap=0, mode="", words=None, design={}):
    """The packet list. words is the length of the frame data, and design comes from design_registers."""
    o = {key.replace("BITSTREAM.", ""): value for key, value in o.items()}
    h = lambda value: f"{value:08x}"
    address = number(o.get("CONFIG.NEXT_CONFIG_ADDR", "0")) & 0x1fffffff
    warm = "CONFIG.NEXT_CONFIG_ADDR" in o and o.get("CONFIG.NEXT_CONFIG_REBOOT", "ENABLE") == "ENABLE"
    start = address | int(o.get("CONFIG.REVISIONSELECT", "00"), 2) << 30 | (o.get("CONFIG.REVISIONSELECT_TRISTATE") == "ENABLE") << 29
    timer = 0x40000000 | number(o["CONFIG.TIMER_CFG"]) & 0x3fffffff if "CONFIG.TIMER_CFG" in o else 0
    if "CONFIG.TIMER_USR" in o:
        timer = 0x80000000 | number(o["CONFIG.TIMER_USR"]) & 0x3fffffff
    flash, extra = bspi(o, mode), 0
    # Streams for 32-bit SPI addresses start with 64 more dummy words and end with 64 fewer NOOPs.
    long = 64 if o.get("CONFIG.SPI_32BIT_ADDR") == "YES" else 0
    result = [["PREAMBLE", 10 + long, "000000bb", "11220044"], ["NOOP", 1]]
    if flash is not None:
        result += [["BSPI", h(flash)], ["CMD", h(0x12)], ["NOOP", 1]]
        extra += 5
    result += [["TIMER", h(timer)], ["WBSTAR", h(start)], ["CMD", h(0xf if warm else 0)], ["NOOP", 1], ["CMD", h(7)], ["NOOP", 2]]
    if "CONFIG.USR_ACCESS" in o:
        result.append(["AXSS", h(number(o["CONFIG.USR_ACCESS"]))])
        extra += 2
    options = [["COR0", h(cor0(o, design))], ["COR1", h(cor1(o))]]
    if o.get("CONFIG.EXTMASTERCCLK_EN", "DISABLE") != "DISABLE" and str(o.get("CONFIG.BPI_1ST_READ_CYCLE", 1)) != "1":
        options.reverse()  # Vivado writes COR1 first for these two options together
    result += [["RBCRC_SW", h(0)], *options, ["IDCODE", h(idcode)]]
    if o.get("CONFIG.SPI_FALL_EDGE") == "YES":
        result.append(["CMD", h(0x13)])
        extra += 2
    ctl = control(o, icap, design)
    result += [["CMD", h(9)], ["NOOP", 1], ["MASK", h(ctl & ~0x100)], ["CTL0", h(ctl)], ["MASK", h(0)], ["CTL1", h(0)], ["NOOP", 8], ["FAR", h(0)], ["CMD", h(1)],
               ["NOOP", 1], ["FDRI"], ["FDRI", f"{words} words"], ["CMD", h(7)], ["NOOP", 2], ["CMD", h(10)], ["NOOP", 1], ["CMD", h(3)], ["NOOP", 100], ["CMD", h(5)], ["NOOP", 1],
               ["FAR", "03be0000"], ["MASK", h(ctl | 0x100)], ["CTL0", h(ctl)], ["CMD", h(7)], ["NOOP", 2], ["CMD", h(13)], ["NOOP", 400 - long - extra]]
    return result


def frame_changes(o, column):
    """Positions that flip relative to default options. column is the frame address of the CFG_CENTER tiles, for example 0x400900."""
    o, result = {key.replace("BITSTREAM.", ""): value for key, value in o.items()}, set()
    def add(base, tokens):
        for token in tokens.split():
            minor, word, bit = token.split("_")
            result.add((base + int(minor, 16), int(word), int(bit)))
    for table, prefix, base in ((PINS, "CONFIG.", column), (GENERAL, "GENERAL.", column), (MONITOR, "GENERAL.", column & ~0x400000)):
        for name, values in table.items():
            if o.get(prefix + name) in values:
                add(base, values[o[prefix + name]])
    if "CONFIG.USERID" in o:
        user = number(o["CONFIG.USERID"])
        for bit in range(32):
            if not user >> bit & 1:
                result.add((column + 0x1a + bit % 2, 68, bit // 2))  # stored inverted
    return result
