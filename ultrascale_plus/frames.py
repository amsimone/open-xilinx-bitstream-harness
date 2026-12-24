#!/usr/bin/env python3
"""Frames of UltraScale+ bitstreams: read them, compute their ECC and the stream CRC, and write a stream again.

list <per-frame CRC bitstream> <output.json>   save the frame layout of the part
check <layout.json> <grid.json> <bitstream> ...   rebuild each stream from its frames without their ECC, byte for byte

Vivado writes the address of every frame when BITSTREAM.GENERAL.PERFRAMECRC is YES. An address holds the block type
(bits 26:24), the row (23:18), the column (17:8) and the frame in the column (7:0). In a normal stream all frames follow
each other, and two empty frames end each row of each block type.

Bits 0 to 47 of words 45 and 46 are the ECC: four copies of a 12-bit code, one for each bit position modulo 4. The four
bits of nibble n of the frame (n = 0 to 743) enter the code with 0x518 + n in bits 0 to 10 and odd parity in bit 11.
The upper half of word 46 holds normal data. Frames with block RAM contents (block type 1) have no ECC.
The contents of a LUT that works as a memory or a shift register count as 0 in the ECC, because the design can change them.
The grid from grid.py tells which columns have such LUTs.
"""

import json
from pathlib import Path
import sys

import numpy

from packets import packets, split

WORDS = 93
ECC = slice(45 * 8, 45 * 8 + 12)  # nibbles
CODES = numpy.array([[(0x518 + n | (1 - bin(0x518 + n).count("1") % 2) << 11) >> i & 1 for i in range(12)] for n in range(WORDS * 8)], "u1")
CODES[ECC] = 0
CRC_REGISTERS = {name: number for number, name in enumerate(["CRC", "FAR", "FDRI", "FDRO", "CMD", "CTL0", "MASK", "STAT", "LOUT", "COR0", "MFWR", "CBC", "IDCODE", "AXSS", "COR1"])}
CRC_REGISTERS |= {"WBSTAR": 16, "TIMER": 17, "R19": 19, "RBCRC_SW": 20, "BOOTSTS": 22, "CTL1": 24, "BSPI": 31}
TABLE = []
for value in range(256):
    for _ in range(8):
        value = value >> 1 ^ (0x82F63B78 if value & 1 else 0)
    TABLE.append(value)


def with_ecc(frames):
    """The frames (one per row, 93 words) with their ECC computed."""
    nibbles = frames[:, :, None] >> numpy.arange(0, 32, 4, dtype="u4") & 15
    nibbles = nibbles.reshape(len(frames), -1).astype("u1")
    checks = numpy.zeros((len(frames), 12), "u4")
    for i in range(12):
        checks[:, i] = numpy.bitwise_xor.reduce(nibbles[:, CODES[:, i] == 1], axis=1)
    result = frames.copy()
    result[:, 45] = sum(checks[:, i] << 4 * i for i in range(8))
    result[:, 46] = frames[:, 46] & 0xffff0000 | sum(checks[:, 8 + i] << 4 * i for i in range(4))
    return result


# LUTs of a CLEM tile: the two mode positions, of which a memory sets one, and the first frame and bit of the contents (4 by 16).
MEMORY = [((9, 19), (11, 18), 8, 0), ((8, 17), (9, 17), 4, 0), ((10, 21), (11, 21), 0, 0), ((8, 21), (9, 21), 0, 16),
          ((9, 25), (10, 25), 4, 16), ((9, 30), (11, 29), 0, 32), ((9, 31), (10, 31), 4, 32), ((8, 30), (9, 29), 8, 32)]


def without_memories(frames, addresses, grid):
    """The frames with the contents of all LUT memories cleared."""
    bits = numpy.unpackbits(frames.astype("<u4").view("u1").reshape(len(frames), -1), axis=1, bitorder="little")
    index = {address: at for at, address in enumerate(addresses)}
    for tile in grid.values():
        if tile["type"] in ("CLEM", "CLEM_R"):
            place = tile["bits"]["CLB_IO_CLK"]
            first, bit = index[place["address"]], place["first"] * 16
            for one, other, frame, column in MEMORY:
                if bits[first + one[0], bit + one[1]] != bits[first + other[0], bit + other[1]]:
                    bits[first + frame:first + frame + 4, bit + column:bit + column + 16] = 0
    return numpy.packbits(bits, axis=1, bitorder="little").reshape(-1).view("<u4").reshape(len(frames), -1).astype("u4")


def crc(value, register, words):
    """Continue the stream CRC (CRC-32C over each word, then the five bits of its register address)."""
    data = numpy.asarray(words, "<u4").tobytes()
    for at in range(0, len(data), 4):
        for byte in data[at:at + 4]:
            value = value >> 8 ^ TABLE[(value ^ byte) & 0xff]
        for shift in range(5):
            value = value >> 1 ^ (0x82F63B78 if (value ^ register >> shift) & 1 else 0)
    return value


def layout(path):
    """Frame addresses in stream order from a per-frame CRC bitstream. None stands for a padding frame."""
    addresses, pending = [], False
    for _, operation, register, payload, _ in packets(split(Path(path).read_bytes())[1]):
        if operation != 2:
            continue
        if register == "FDRI" and len(payload) == WORDS:
            pending = True
        elif register == "FAR" and pending:
            pending = False
            if not addresses or addresses[-1] != int(payload[0]):
                addresses.append(int(payload[0]))
    return addresses


def in_stream(addresses):
    """The addresses with None for the two padding frames after each row of each block type."""
    result = []
    for at, address in enumerate(addresses):
        result.append(address)
        if at + 1 == len(addresses) or addresses[at + 1] >> 18 != address >> 18:
            result += [None, None]
    return result


def read(path, addresses):
    """The frames of a normal bitstream as an array in the order of addresses."""
    blocks = [payload for _, operation, register, payload, _ in packets(split(Path(path).read_bytes())[1]) if operation == 2 and register == "FDRI" and len(payload)]
    order = in_stream(addresses)
    if len(blocks) != 1 or len(blocks[0]) != WORDS * len(order):
        raise ValueError(f"{path}: expected one block of {len(order)} frames")
    frames = blocks[0].reshape(-1, WORDS)
    padding = numpy.array([address is None for address in order])
    if frames[padding].any():
        raise ValueError(f"{path}: a padding frame has contents")
    return frames[~padding]


def rebuild(path, addresses, grid):
    """The stream of a bitstream with frame contents, ECC and CRC values computed anew. Other packets are copied."""
    head, words = split(Path(path).read_bytes())
    frames = read(path, addresses).copy()
    logic = numpy.array(addresses) >> 24 == 0
    frames[logic, 45] = 0
    frames[logic, 46] &= 0xffff0000
    checked = with_ecc(without_memories(frames, addresses, grid)[logic])
    frames[logic, 45] = checked[:, 45]
    frames[logic, 46] |= checked[:, 46] & 0xffff
    padding = numpy.array([address is None for address in in_stream(addresses)])
    stream = numpy.zeros((len(padding), WORDS), "u4")
    stream[~padding] = frames
    result, value, checks = words.copy(), 0, 0
    for _, operation, register, payload, at in packets(words):
        if operation != 2 or not len(payload):
            continue
        place = slice(at + 1, at + 1 + len(payload))
        if register == "FDRI":
            result[place] = stream.reshape(-1)
        if register == "CRC":
            result[place], value, checks = value, 0, checks + 1
        elif register == "CMD" and int(payload[0]) == 7:
            value = 0
        else:
            value = crc(value, CRC_REGISTERS[register], result[place])
    return head + result.astype(">u4").tobytes(), checks


def main():
    command, first, *others = sys.argv[1:]
    if command == "list":
        addresses = layout(first)
        columns = {}
        for address in addresses:
            columns[address >> 8] = columns.get(address >> 8, 0) + 1
        if [column << 8 | frame for column, count in sorted(columns.items()) for frame in range(count)] != addresses:
            raise SystemExit("The frames of a column are not numbered from 0")
        blocks = {}
        for column, count in sorted(columns.items()):
            blocks.setdefault(str(column >> 16), {}).setdefault(str(column >> 10 & 63), []).append(count)
        Path(others[0]).write_text(json.dumps({"words_per_frame": WORDS, "frames": len(addresses), "frames_per_column": blocks}) + "\n")
        print(len(addresses), "frames")
    elif command == "check":
        addresses = addresses_of(first)
        grid = json.loads(Path(others[0]).read_text())
        for path in others[1:]:
            stream, checks = rebuild(path, addresses, grid)
            print(path, "identical" if stream == Path(path).read_bytes() else "DIFFERENT", f"{checks} CRC values")


def addresses_of(path):
    """All frame addresses of a saved layout."""
    blocks = json.loads(Path(path).read_text())["frames_per_column"]
    return [int(block) << 24 | int(row) << 18 | column << 8 | frame for block, rows in blocks.items() for row, counts in rows.items() for column, count in enumerate(counts) for frame in range(count)]


if __name__ == "__main__":
    main()
