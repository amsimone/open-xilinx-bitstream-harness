#!/usr/bin/env python3
"""Run the patterns of block_bench.py on the board and compare with the simulation. Needs pyftdi.

measure_bench.py <layout.json> <runs> <streams> <report.json> --variants ...

The simulation of each setting with another value tells whether these patterns can see that setting. "seen" lists the settings where
the board agrees with the right value and the other value would have shown.
"""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import struct
import sys
import time

sys.path.insert(0, str(Path(__file__).parent))
from block_bench import BLOCKS, number, width
from jtag import USER1, Board


def exchange(board, vectors, size, batch=24):
    """Shift every vector in and return what came out, which is the state before it."""
    count, result = size // 8, []
    board.instruction(USER1)
    for start in range(0, len(vectors), batch):
        part, command = vectors[start:start + batch], b""
        for value in part:
            data = value.to_bytes(count, "little")
            command += bytes([0x4B, 2, 0b001]) + bytes([0x39]) + struct.pack("<H", count - 2) + data[:-1] + bytes([0x3B, 6, data[-1]]) + bytes([0x6B, 0, 1 | (data[-1] >> 7) << 7])
            # Update, then 21 cycles in Run-Test/Idle, over 1 us, for the clock steps.
            command += bytes([0x4B, 6, 0b0000001]) + bytes([0x4B, 6, 0]) * 2
        board.usb.write_data(command + bytes([0x87]))
        reply = board.receive((count + 1) * len(part))
        for i in range(len(part)):
            one = reply[i * (count + 1):(i + 1) * (count + 1)]
            result.append(int.from_bytes(one[:-2] + bytes([one[-2] >> 1 | (one[-1] >> 7) << 7]), "little"))
    return result


def spans():
    """{block: (first input bit, input bits, first output bit, output bits)}"""
    result, at_in, at_out = {}, 0, 0
    for block in BLOCKS:
        ins, outs = width(block, 1), width(block, 2)
        start = result["dsp"][0] if block == "dsp2" else at_in
        result[block] = (start, ins, at_out, outs)
        at_in += 0 if block == "dsp2" else ins
        at_out += outs
    return result


def pin_of(block, bit):
    for pin, size in BLOCKS[block][2].items():
        if bit < size:
            return f"{pin}[{bit}]"
        bit -= size


def defined(block, settings, inputs, model):
    """A function (step, pin) -> whether the documentation defines the output there.

    The flags and counters of a FIFO are undefined before its first reset, the outputs of an IN_FIFO or OUT_FIFO while it is empty, and the
    overflow flags of a DSP without its output register. For RDADDRECC the model keeps the old address when a write goes to the address
    that is read at the same edge. The chip gives the new address.
    """
    if block == "dsp":
        return lambda step, pin: settings["dsp"]["PREG"] or "FLOW" not in pin
    if "fifo" in block or block.startswith("sync"):
        if block.endswith("_fifo"):
            at, empty = 0, None
            for name, size in BLOCKS[block][2].items():
                empty = at if name == "EMPTY" else empty
                at += size
            return lambda step, pin: step >= 60 and (pin[0] != "Q" or model[step][::-1][empty] == "0")
        return lambda step, pin: step >= 60
    if block == "wide36":
        at, place = 0, {}
        for name, size in BLOCKS[block][1].items():
            place[name] = at, size
            at += size
        get = lambda step, name: int(inputs[step][2:], 2) >> place[name][0] & (1 << place[name][1]) - 1
        same = [get(step, "ADDRARDADDR") >> 6 == get(step, "ADDRBWRADDR") >> 6 for step in range(len(inputs))]
        # While RSTREG is active the chip holds the registers of the address and of both flags. The model loads them.
        s = settings["wide36"]
        held = [s["DOA_REG"] and get(step, "RSTREGARSTREG") ^ number(s.get("IS_RSTREGARSTREG_INVERTED", 0)) for step in range(len(inputs))]
        # The register adds one clock, so the last few steps count.
        recent = lambda table, step: any(table[max(0, step - 12):step + 1])
        return lambda step, pin: not (pin.startswith("RDADDRECC") and recent(same, step) or pin.startswith(("RDADDRECC", "SBITERR", "DBITERR")) and recent(held, step))
    return lambda step, pin: True


def vectors_of(place, runs, variant, size):
    """The patterns of all blocks as values of the JTAG register. The clock levels are the two top bits."""
    lines = {block: (runs / block / f"{variant}.in").read_text().split() for block in BLOCKS if block != "dsp2"}
    return [int(step[0][:2], 2) << size - 2 | sum(int(line[2:], 2) << place[block][0] for block, line in zip(lines, step)) for step in zip(*lines.values())]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("layout", type=Path)
    parser.add_argument("runs", type=Path)
    parser.add_argument("streams", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--variants", type=int, nargs="+", required=True)
    args = parser.parse_args()
    size, place = json.loads(args.layout.read_text())["width"], spans()
    simulated = [block for block in BLOCKS if block != "dsp2"]
    settings = json.loads((args.runs / "settings.json").read_text())
    board, report = Board(), {}
    try:
        for variant in args.variants:
            lines = {block: (args.runs / block / f"{variant}.in").read_text().split() for block in simulated}
            vectors = vectors_of(place, args.runs, variant, size)
            seconds = board.load((args.streams / f"{variant}.bin").read_bytes())
            start = time.time()
            answers = exchange(board, vectors + vectors[-1:], size)[1:]
            took = time.time() - start
            if any(answer >> size - 8 != 0x5A for answer in answers):
                raise RuntimeError("the marker of the design is missing")
            (args.report.parent / f"answers-{variant}.json").write_text(json.dumps([hex(a) for a in answers]))
            for block in simulated:
                _, _, at, outs = place[block]
                outs *= 2 if block == "dsp" else 1
                names = [pin_of(block, bit) if bit < width(block, 2) else "2nd " + pin_of("dsp2", bit - width(block, 2)) for bit in reversed(range(outs))]
                base = (args.runs / block / f"{variant}.out").read_text().split()[1:]
                real = [f"{answer >> at & (1 << outs) - 1:0{outs}b}" for answer in answers]

                def compare(tag):
                    """(compared bits, wrong {pin: count}, first wrong step)"""
                    model = (args.runs / block / f"{tag}.out").read_text().split()[1:]
                    if len(model) != len(real):
                        return None
                    valid = defined(block, settings[variant], lines[block], base)
                    compared, wrong, first = 0, defaultdict(int), None
                    for step, (a, b) in enumerate(zip(real, model)):
                        for i, (c, d) in enumerate(zip(a, b)):
                            if d in "01" and valid(step, names[i]):
                                compared += 1
                                if c != d:
                                    wrong[names[i]] += 1
                                    first = step if first is None else first
                    return compared, dict(wrong), first

                right = compare(f"{variant}")
                if right is None:
                    report[f"{variant} {block}"] = {"model": "no result"}
                    continue
                entry = {"compared": right[0], "wrong": sum(right[1].values()), "pins": dict(sorted(right[1].items(), key=lambda x: -x[1])[:8]), "first": right[2], "seen": [], "unseen": []}
                for path in sorted((args.runs / block).glob(f"{variant}-*.out")):
                    other = compare(path.stem)
                    if other:
                        entry["seen" if sum(other[1].values()) > entry["wrong"] else "unseen"].append(path.stem.split("-", 1)[1])
                report[f"{variant} {block}"] = entry
                print(f"{variant:3d} {block:8s} {right[0]:9d} bits, {entry['wrong']:6d} wrong, first at {right[2]}, {entry['pins'] if right[1] else ''} settings seen {len(entry['seen'])}, not {len(entry['unseen'])}", flush=True)
            print(f"    loaded in {seconds:.2f} s, {len(vectors)} steps in {took:.2f} s, {board.temperature():.1f} C")
    finally:
        board.close()
    args.report.write_text(json.dumps(report, indent=1) + "\n")


if __name__ == "__main__":
    main()
