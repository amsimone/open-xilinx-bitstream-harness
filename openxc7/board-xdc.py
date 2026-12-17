#!/usr/bin/env python3
"""Write an XDC for the generic fixtures from a board record in boards/<board>.json.

Usage: board-xdc.py <board> [port ...]. With no ports, every pin in the record is written.
Ports use the fixture names: clk, led[0], led[1], ... The clock gets a create_clock with the
board's period. Use the board's part through XC7_PART, for example XC7_PART=$(board-xdc.py --part pynq-z2).
"""
import sys

import xc7target


def main():
    args = sys.argv[1:]
    if args[:1] == ["--part"] and len(args) == 2:
        print(xc7target.board(args[1])["part"])
        return
    if not args:
        raise SystemExit(__doc__)
    record = xc7target.board(args[0])
    ports = args[1:] or list(record["pins"])
    for port in ports:
        pin = record["pins"][port]
        print(f"set_property -dict {{PACKAGE_PIN {pin['package_pin']} IOSTANDARD {pin['iostandard']}}} [get_ports {{{port}}}]")
    for port in ports:
        if "period_ns" in record["pins"][port]:
            print(f"create_clock -period {record['pins'][port]['period_ns']} [get_ports {port}]")


if __name__ == "__main__":
    main()
