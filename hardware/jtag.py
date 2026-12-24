#!/usr/bin/env python3
"""Load and read a Basys 3 over its USB port, without Vivado. Needs pyftdi. Only the volatile configuration memory is written."""

import struct
import time

from pyftdi.ftdi import Ftdi

IDCODE, USER1, CFG_IN, CFG_OUT, JPROGRAM, JSTART, NOOP, XADC_DRP = 0x09, 0x02, 0x05, 0x04, 0x0B, 0x0C, 0x14, 0x37
XC7A35T = 0x0362D093


class Board:
    def __init__(self, url="ftdi://0x0403:0x6010/1"):
        self.usb = Ftdi()
        self.usb.open_mpsse_from_url(url, direction=0xEB, initial=0xE8, frequency=15e6)
        self.usb.write_data(bytes([0x80, 0xE8, 0xEB, 0x82, 0x00, 0x60, 0x8A, 0x97, 0x8D, 0x86, 1, 0]))  # 15 MHz
        self.tms("11111" "0")
        found = self.read_register(IDCODE, 32)
        if found & 0x0FFFFFFF != XC7A35T:
            self.close()
            raise RuntimeError(f"expected an XC7A35T, found {found:08x}")

    def close(self):
        self.usb.close()

    def tms(self, bits, tdi=0):
        for i in range(0, len(bits), 6):
            part = bits[i:i + 6]
            self.usb.write_data(bytes([0x4B, len(part) - 1, sum(1 << k for k, b in enumerate(part) if b == "1") | tdi << 7]))

    def instruction(self, code):
        """From Run-Test/Idle and back."""
        self.tms("1100")
        self.usb.write_data(bytes([0x1B, 4, code & 31]))
        self.tms("1", code >> 5 & 1)
        self.tms("10")

    def write_register(self, code, data):
        """Shift bytes into a data register, highest bit of each byte first, as the configuration logic wants them."""
        self.instruction(code)
        self.tms("100")
        body, last = data[:-1], data[-1]
        for i in range(0, len(body), 65536):
            part = body[i:i + 65536]
            self.usb.write_data(bytes([0x11]) + struct.pack("<H", len(part) - 1) + part)
        self.usb.write_data(bytes([0x13, 6, last]))
        self.tms("1", last & 1)
        self.tms("10")

    def receive(self, count, limit=3):
        """The answer comes once everything sent before has gone out."""
        reply, end = bytearray(), time.time() + limit
        while len(reply) < count:
            reply += self.usb.read_data_bytes(count - len(reply), attempt=1)
            if time.time() > end:
                raise RuntimeError(f"{len(reply)} of {count} bytes from the USB port")
        return bytes(reply)

    def read_register(self, code, bits, value=0):
        """Exchange a data register of a whole number of bytes, lowest bit first."""
        self.instruction(code)
        self.tms("100")
        count, data = bits // 8, value.to_bytes(bits // 8, "little")
        command = bytes([0x39]) + struct.pack("<H", count - 2) + data[:-1] + bytes([0x3B, 6, data[-1]]) + bytes([0x6B, 0, 1 | (data[-1] >> 7) << 7, 0x87])
        self.usb.write_data(command)
        reply = self.receive(count + 1)
        self.tms("10")
        top = reply[-2] >> 1 | (reply[-1] >> 7) << 7
        return int.from_bytes(reply[:-2] + bytes([top]), "little")

    def idle(self, clocks):
        for _ in range(0, clocks, 6):
            self.tms("000000")

    def load(self, stream):
        """Configure the whole device from a raw stream or .bit file. Returns the seconds it took."""
        start = time.time()
        self.instruction(JPROGRAM)
        self.instruction(NOOP)
        time.sleep(0.03)
        self.write_register(CFG_IN, stream)
        self.instruction(JSTART)
        self.idle(2000)
        self.instruction(NOOP)
        self.tms("11111" "0")
        if not self.done():
            raise RuntimeError("the device did not start")
        return time.time() - start

    def done(self):
        self.tms("1100")
        self.usb.write_data(bytes([0x3B, 4, NOOP & 31, 0x6B, 0, 1 | (NOOP >> 5) << 7, 0x87]))
        reply = self.receive(2)
        self.tms("10")
        return bool(reply[1] >> 7)

    def temperature(self):
        self.read_register(XADC_DRP, 32, 1 << 26)
        time.sleep(0.001)
        return (self.read_register(XADC_DRP, 32, 0) & 0xFFFF) / 65536 * 503.975 - 273.15


def instrument(board, count=32):
    """(sweep number, counts) of ring_oscillators.py."""
    value = board.read_register(USER1, 24 * count + 16)
    if value >> 24 * count + 8 != 0xA5:
        raise RuntimeError("the instrument does not answer")
    return value >> 24 * count & 255, [value >> 24 * i & 0xFFFFFF for i in range(count)]


def period(count):
    """Nanoseconds from one count, with a window of 2^19 cycles of 10 ns."""
    return 2 ** 19 * 10 / count
