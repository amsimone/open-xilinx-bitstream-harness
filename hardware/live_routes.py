#!/usr/bin/env python3
"""Exchange routes of ring_oscillators.py while the design runs, frame by frame, and measure them. Needs pyftdi.

Two bitstreams that differ only in routes give the frames to write. The old route is opened first and the new one closed after
that, so no wire has two drivers in between. The packets follow a Vivado difference bitstream without its shutdown and restart.
"""

import argparse
import json
from pathlib import Path
import struct
import sys
import time

sys.path.insert(0, str(Path(__file__).parents[1] / "openxc7"))
from jtag import CFG_IN, NOOP, XC7A35T, Board, instrument, period
from part_layout import read_part_layout

WORDS, NOP = 101, 0x20000000


def frame_ecc(words):
    syndrome = 0
    for index, word in enumerate(words):
        first = 0x1320 + 32 * (index + (index >= 7) + (index >= 38))
        data = word & ~0x1FFF if index == 50 else word
        while data:
            low = data & -data
            syndrome ^= first + low.bit_length() - 1
            data ^= low
    return (syndrome ^ ((syndrome & 0xFFF).bit_count() & 1) << 12) & 0x1FFF


def read_frames(path, layout):
    """{frame address: words} of a full bitstream."""
    data = path.read_bytes()
    start = data.index(bytes.fromhex("AA995566"))
    words = struct.unpack(f">{(len(data) - start) // 4}I", data[start:start + (len(data) - start) // 4 * 4])
    at = next(i for i, word in enumerate(words) if word >> 27 == 0b01010 and word & 0x7FFFFFF > 100000) + 1
    frames, row = {}, None
    for address, count in layout:
        if row is not None and address >> 17 != row:
            at += 2 * WORDS
        row = address >> 17
        for i in range(count):
            frames[address + i] = words[at:at + WORDS]
            at += WORDS
    return frames


def packets(frames):
    """A stream that writes single frames into a running device."""
    words = [0xFFFFFFFF, 0xAA995566, NOP, 0x30008001, 7, NOP, NOP, 0x30018001, XC7A35T]
    for address, data in sorted(frames.items()):
        # One empty frame pushes the last one out of the buffer.
        words += [0x30008001, 1, NOP, 0x30002001, address, NOP, 0x30004000 | 2 * WORDS, *data, *[0] * WORDS]
    words += [0x30008001, 7, NOP, NOP, 0x30008001, 13, *[NOP] * 8]
    return struct.pack(f">{len(words)}I", *words)


def steps(now, wanted):
    """The frames that open what goes, then the frames that close what comes."""
    changed = [address for address in now if now[address] != wanted[address]]
    result = []
    for keep in ([[a & b for a, b in zip(now[f], wanted[f])] for f in changed], [list(wanted[f]) for f in changed]):
        for words in keep:
            words[50] = words[50] & ~0x1FFF | frame_ecc(words)
        result.append(dict(zip(changed, keep)))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("part_yaml", type=Path)
    parser.add_argument("base", type=Path)
    parser.add_argument("streams", type=Path, help="folder with <variant>.bin")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    _, layout = read_part_layout(args.part_yaml)
    base = read_frames(args.base, layout)
    wrong = sum(words[50] & 0x1FFF != frame_ecc(words) for words in base.values())
    if wrong:
        raise SystemExit(f"{wrong} frames of the base design have another ECC than computed")
    paths = sorted(args.streams.glob("*.bin"), key=lambda path: int(path.stem))
    plans, now = [], base
    for path in [*paths, args.base]:
        wanted = read_frames(path, layout)
        plans.append((path.stem, [packets(step) for step in steps(now, wanted)], sum(now[f] != wanted[f] for f in now)))
        now = wanted
    board, result = Board(), {"base": [], "variants": {}}
    try:
        board.load(args.base.read_bytes())
        time.sleep(0.5)
        sweeps = [instrument(board)[0]]
        begun = time.time()
        for name, streams, count in plans:
            start = time.time()
            for stream in streams:
                board.write_register(CFG_IN, stream)
                board.instruction(NOOP)
            running = board.done()  # answers after the last frame has gone out
            seconds = time.time() - start
            if not running:
                raise RuntimeError(f"the device stopped at {name}")
            first, readings = instrument(board)[0], []
            while (instrument(board)[0] - first) % 256 < 2:
                time.sleep(0.02)
            for _ in range(3):
                sweep, counts = instrument(board)
                readings.append([period(c) if c else 0 for c in counts])
                time.sleep(0.19)
            sweeps.append(sweep)
            entry = {"periods": [sum(r) / len(r) for r in zip(*readings)], "frames": count, "milliseconds": round(1000 * seconds, 2), "bytes": sum(map(len, streams)), "temperature": round(board.temperature(), 2)}
            if name == args.base.stem:
                result["base"].append(entry)
            else:
                result["variants"][name] = entry
        elapsed = time.time() - begun
    finally:
        board.close()
    done = sum((b - a) % 256 for a, b in zip(sweeps, sweeps[1:]))
    result["sweeps"], result["seconds"] = done, round(elapsed, 2)
    args.output.write_text(json.dumps(result, indent=1) + "\n")
    times = [entry["milliseconds"] for entry in result["variants"].values()]
    print(f"{len(times)} exchanges of all routes, {min(times)} to {max(times)} ms each, {done} sweeps in {elapsed:.2f} s without a restart ({elapsed / done * 1000:.2f} ms per sweep)")


if __name__ == "__main__":
    main()
