#!/usr/bin/env python3
"""Parse the configuration packets of a 7-series bitstream, and generate the sweep of all Vivado bitstream options."""

import re
import struct
import sys

REGISTERS = {0: "CRC", 1: "FAR", 2: "FDRI", 3: "FDRO", 4: "CMD", 5: "CTL0", 6: "MASK", 7: "STAT", 8: "LOUT", 9: "COR0", 10: "MFWR", 11: "CBC", 12: "IDCODE",
             13: "AXSS", 14: "COR1", 16: "WBSTAR", 17: "TIMER", 19: "RBCRC_SW", 22: "BOOTSTS", 24: "CTL1", 31: "BSPI"}


def payload(data):
    """The words after the header, without the header fields that hold names and times."""
    sync = data.index(b"\xaa\x99\x55\x66")
    start = sync
    while data[start - 4:start] in (b"\xff\xff\xff\xff", b"\x00\x00\x00\xbb", b"\x11\x22\x00\x44", b"\x00\x00\x00\x00"):
        start -= 4
    body = data[start:]
    return struct.unpack(f">{len(body) // 4}I", body[:len(body) // 4 * 4]), (sync - start) // 4


def packets(data):
    """The ordered list of [register, words...] writes. Frame data appears only as its length."""
    words, at = payload(data)
    result, at, register = [["PREAMBLE", words[:at].count(0xffffffff), *(f"{w:08x}" for w in words[:at] if w != 0xffffffff)]], at + 1, None
    while at < len(words):
        word = words[at]
        kind, operation = word >> 29, word >> 27 & 3
        at += 1
        if kind == 1:
            register, count = word >> 13 & 0x3fff, word & 0x7ff
        elif kind == 2:
            count = word & 0x7ffffff
        else:
            result.append(["RAW", f"{word:08x}"])
            continue
        if operation == 0:
            if result[-1][0] == "NOOP":
                result[-1][1] += 1
            else:
                result.append(["NOOP", 1])
            continue
        values = words[at:at + count]
        at += count
        name = REGISTERS.get(register, f"REG{register}")
        if operation == 1:
            result.append([f"READ {name}", count])
        elif len(values) > 16:
            result.append([name, f"{len(values)} words"])
        elif values or kind == 1:
            result.append([name, *(f"{v:08x}" for v in values)])
    return result


def registers(data):
    """Final value written to each register before the frame data and after it."""
    result, late = {}, False
    for name, *values in packets(data):
        if name == "FDRI" and values:
            late = True
        elif name not in ("NOOP", "RAW", "PREAMBLE") and values and name not in ("CRC", "CMD", "FAR"):
            result.setdefault(name + (".end" if late else ""), []).append(" ".join(map(str, values)))
    return result


NUMERIC = {"BITSTREAM.CONFIG.USERID": [f"0x{1 << b:08X}" for b in (0, 7, 31)], "BITSTREAM.CONFIG.USR_ACCESS": [f"0x{1 << b:08X}" for b in (0, 13, 31)],
           "BITSTREAM.CONFIG.TIMER_CFG": [f"0x{1 << b:08X}" for b in range(0, 24, 3)] + ["0x00FFFFFF"], "BITSTREAM.CONFIG.TIMER_USR": [f"0x{1 << b:08X}" for b in range(0, 24, 3)],
           "BITSTREAM.CONFIG.NEXT_CONFIG_ADDR": [f"0x{1 << b:08X}" for b in range(0, 32, 3)]}


def cases(listing):
    """One case per value, from lines 'P property = default :: value,value'."""
    result = [("base", [])]
    for name, values in re.findall(r"^P (\S+) = .*? :: (.*)$", listing, re.M):
        if name.startswith("BITSTREAM.ENCRYPTION") or name == "BITSTREAM.GENERAL.COMPRESS":
            continue
        for value in NUMERIC.get(name) or [v for v in values.split(",") if v]:
            extra = []
            if name == "CONFIG_VOLTAGE":
                extra = [("CFGBVS", "VCCO" if float(value) > 1.8 else "GND")]
            elif name == "CFGBVS":
                extra = [("CONFIG_VOLTAGE", "3.3" if value == "VCCO" else "1.8")]
            result.append((re.sub(r"[^A-Za-z0-9]+", "_", f"{name.replace('BITSTREAM.', '')}_{value}"), [(name, value), *extra]))
    return result


if __name__ == "__main__":
    for name, settings in cases(open(sys.argv[1]).read()):
        print("\t".join([name, *(f"{key}={value}" for key, value in settings)]))
