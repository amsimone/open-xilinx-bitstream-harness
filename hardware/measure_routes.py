#!/usr/bin/env python3
"""Load the bitstreams of patch_routes.py on a Basys 3 and measure the period of every oscillator. Needs pyftdi.

Writes one JSON with the periods in ns. The base design is measured again after every ten variants, to show drift.
"""

import argparse
import json
from pathlib import Path
import time

from jtag import Board, instrument, period


def measure(board, stream):
    seconds = board.load(stream.read_bytes())
    first = time.time()
    while instrument(board)[0] < 2:  # one count in a first sweep read 0 once, for an unknown reason
        if time.time() - first > 3:
            raise RuntimeError(f"no complete sweep from {stream}")
        time.sleep(0.05)
    readings = []
    for _ in range(3):
        sweep, counts = instrument(board)
        if min(counts) == 0:
            raise RuntimeError(f"{stream}: oscillators without pulses: {[i for i, c in enumerate(counts) if not c]}")
        readings.append([period(c) for c in counts])
        time.sleep(0.19)
    return {"periods": [sum(r) / len(r) for r in zip(*readings)], "spread_ps": max(1000 * (max(r) - min(r)) for r in zip(*readings)), "temperature": round(board.temperature(), 2), "load_seconds": round(seconds, 2)}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base", type=Path)
    parser.add_argument("streams", type=Path, help="folder with <variant>.bin")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    board, result = Board(), {"base": [], "variants": {}}
    try:
        measure(board, args.base)  # warm up
        for number, stream in enumerate(sorted(args.streams.glob("*.bin"), key=lambda path: int(path.stem))):
            if number % 10 == 0:
                result["base"].append(measure(board, args.base))
            result["variants"][stream.stem] = measure(board, stream)
        result["base"].append(measure(board, args.base))
        board.load(args.base.read_bytes())
    finally:
        board.close()
    args.output.write_text(json.dumps(result, indent=1) + "\n")
    print(len(result["variants"]), "variants, largest spread of repeated readings", round(max(v["spread_ps"] for v in result["variants"].values()), 2), "ps of period")


if __name__ == "__main__":
    main()
