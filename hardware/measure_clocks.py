#!/usr/bin/env python3
"""Measure every variant of clock_bench.py on the board. Needs pyftdi. measure_clocks.py <layout.json> <streams> <output.json> --count n"""

import argparse
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).parent))
from clock_bench import NAMES, PAIRS
from jtag import USER1, Board

WINDOW, SAMPLES = 2 ** 17, 2 ** 21


class Bench:
    def __init__(self, board, layout):
        self.board, self.size, self.results = board, layout["width"], layout["results"]

    def command(self, start=0, enable=0, write=0, address=0, value=0, reset=0):
        """Returns the state before the command."""
        word = 0xC3 << self.size - 8 | reset << 27 | value << 11 | address << 4 | write << 3 | enable << 1 | start
        return self.decode(self.board.read_register(USER1, self.size, word))

    def decode(self, word):
        if word >> self.size - 8 != 0xC3:
            raise RuntimeError("the design does not answer")
        field = lambda at, width: word >> at & (1 << width) - 1
        n = len(NAMES)
        return {"ticks": [field(24 * i, 24) for i in range(n)], "high": [field(24 * (n + i), 24) for i in range(n)], "both": [field(24 * (2 * n + i), 24) for i in range(len(PAIRS))],
                "answer": field(self.size - 32, 16), "locked": field(self.size - 15, 2), "done": field(self.size - 13, 1), "busy": field(self.size - 12, 1)}

    def port(self, which, address, value=None):
        """Read or write a register of the MMCM (0) or PLL (1) through its register port."""
        self.command(enable=1 << which, write=int(value is not None), address=address, value=value or 0)
        self.board.idle(60)
        return self.command()["answer"]

    def measure(self):
        self.command(start=1)
        time.sleep(0.05)
        for _ in range(100):
            state = self.command()
            if state["done"] and not state["busy"]:
                break
            time.sleep(0.01)
        return {"locked": state["locked"], "MHz": [t / WINDOW * 100 for t in state["ticks"]], "high": [h / SAMPLES for h in state["high"]], "both": [b / SAMPLES for b in state["both"]]}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("layout", type=Path)
    parser.add_argument("streams", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--count", type=int, required=True)
    args = parser.parse_args()
    layout, board, result = json.loads(args.layout.read_text()), Board(), []
    try:
        for variant in range(args.count):
            board.load((args.streams / f"{variant}.bin").read_bytes())
            bench = Bench(board, layout)
            time.sleep(0.02)
            entry = [bench.measure() for _ in range(3)]
            ports = [[bench.port(which, address) for address in (*range(0x06, 0x17), 0x18, 0x19, 0x1A, 0x28, 0x4E, 0x4F)] for which in (0, 1)]
            result.append({"runs": entry, "ports": ports, "temperature": board.temperature()})
            print(variant, "locked", entry[-1]["locked"], [round(f, 3) for f in entry[-1]["MHz"]][:4], flush=True)
    finally:
        board.close()
    args.output.write_text(json.dumps(result) + "\n")


if __name__ == "__main__":
    main()
