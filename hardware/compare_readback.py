#!/usr/bin/env python3
"""Compare the readback of readback.tcl with the stream that was loaded. Block RAM and LUT RAM contents may differ by design."""

import argparse
from collections import Counter
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / "openxc7"))
from live_routes import WORDS, read_frames
from part_layout import read_part_layout


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("part_yaml", type=Path)
    parser.add_argument("stream", type=Path)
    parser.add_argument("readback", type=Path)
    args = parser.parse_args()
    _, layout = read_part_layout(args.part_yaml)
    data = args.readback.read_bytes()
    words, at, row, different, compared = struct.unpack(f">{len(data) // 4}I", data), WORDS, None, Counter(), 0  # one frame comes first
    for address, sent in read_frames(args.stream, layout).items():
        if row is not None and address >> 17 != row:
            at += 2 * WORDS
        row = address >> 17
        for a, b in zip(sent, words[at:at + WORDS], strict=True):
            different[address >> 23] += (a ^ b).bit_count()
        at, compared = at + WORDS, compared + 32 * WORDS
    print(f"{compared} bits compared, different: {different[0]} in logic and routing, {different[1]} in block RAM contents")


if __name__ == "__main__":
    main()
