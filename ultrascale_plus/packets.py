"""Read the configuration packets of an UltraScale+ bitstream (UG570: type 1 and type 2 packets of 32-bit words)."""

import numpy

SYNC = b"\xaa\x99\x55\x66"
REGISTERS = {0: "CRC", 1: "FAR", 2: "FDRI", 3: "FDRO", 4: "CMD", 5: "CTL0", 6: "MASK", 7: "STAT", 8: "LOUT", 9: "COR0", 10: "MFWR", 11: "CBC", 12: "IDCODE", 13: "AXSS",
             14: "COR1", 16: "WBSTAR", 17: "TIMER", 20: "RBCRC_SW", 22: "BOOTSTS", 24: "CTL1", 31: "BSPI"}


def split(data):
    """The bytes up to and including the sync word, and the words after it."""
    start = data.index(SYNC) + 4
    if (len(data) - start) % 4:
        raise ValueError("The stream does not end on a word")
    return data[:start], numpy.frombuffer(data, ">u4", offset=start).astype("u4")


def packets(words):
    """Yield (type, operation, register, payload words, position) in stream order. Operation 0 is NOOP, 1 read, 2 write."""
    at, register = 0, None
    while at < len(words):
        header = int(words[at])
        kind, operation = header >> 29, header >> 27 & 3
        if kind == 1:
            register, count = header >> 13 & 0x1f, header & 0x7ff
        elif kind == 2:
            count = header & 0x7ffffff
        else:
            raise ValueError(f"Word {at} is no packet header: {header:08x}")
        yield kind, operation, REGISTERS.get(register, f"R{register}"), words[at + 1:at + 1 + count] if operation else words[at + 1:at + 1], at
        at += 1 + (count if operation else 0)
