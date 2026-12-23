#!/usr/bin/env python3
"""Generate designs for slice multiplexers, tied DSP pins and disabled input buffers, for random_probe.tcl and the part in XC7_PART.

Vivado packs registered sums, carries, wide multiplexers and dual look-up tables into slices in every way they allow.
DSP48E1 pins tied to random constants use the tie-offs of the DSP tile.
"""

import argparse
import json
from pathlib import Path

from generate_fabric_probes import dsp
from generate_hard_block_probes import BOARDS, Design
from generate_io_logic_probes import read_pads
from verify_upstream_update import database
import xc7target


def generate(folder, seed, package_pins):
    d = Design(f"packing-{seed}", xc7target.PART)
    r = d.random
    for i in range(90):
        width, shape = r.choice([1, 2, 3, 4, 5, 7, 8, 11]), r.choice(["sum", "carry", "both", "plain", "compare"])
        a, b = d.state(width), d.state(width)
        name = f"add{i}"
        d.body.append(f"    wire [{width}:0] {name}_s = {{1'b0, {a}}} + {{1'b0, {b}}} + {d.state()};")
        control = r.choice(["", f"if ({d.state()}) ", f"if ({d.state()}) {name}_q <= 0; else "])
        if shape == "plain":
            d.outputs.append(f"{name}_s")
        elif shape == "compare":
            d.body.append(f"    reg {name}_q = 0; always @(posedge clock) {control}{name}_q <= {a} < {b};")
            d.outputs.append(f"{name}_q")
        else:
            d.body.append(f"    reg [{width}:0] {name}_q = 0; always @(posedge clock) {control}{name}_q <= {name}_s;")
            d.outputs.append(f"{name}_q" if shape != "carry" else f"{name}_q[{width}]")
            if shape == "both":
                d.outputs.append(f"{name}_s")
    for i in range(120):
        size = r.choice([8, 8, 16])
        select = d.state(3 if size == 8 else 4)
        name = f"mux{i}"
        d.body.append(f"    wire [{size - 1}:0] {name}_d = {d.state(size)}; wire {name}_o = {name}_d[{select}];")
        if r.random() < 0.6:
            d.body.append(f"    reg {name}_q = {r.choice([0, 1])}; always @(posedge clock) {name}_q <= {name}_o;")
            d.outputs.append(f"{name}_q")
        if r.random() < 0.6:
            d.outputs.append(f"{name}_o")
    # Two functions of the same five inputs share a table, with either output registered or not.
    for i in range(150):
        inputs, name = [d.state() for _ in range(5)], f"pair{i}"
        d.wire(f"{name}_6", observe=False), d.wire(f"{name}_5", observe=False)
        d.cell("LUT6_2", name, {"INIT": d.value(64)}, {f"I{n}": wire for n, wire in enumerate(inputs)} | {"I5": "1'b1", "O6": f"{name}_6", "O5": f"{name}_5"})
        for output in "65":
            way = r.choice(["register", "wire", "both"])
            if way != "wire":
                d.body.append(f"    reg {name}_q{output} = 0; always @(posedge clock) {name}_q{output} <= {name}_{output};")
                d.outputs.append(f"{name}_q{output}")
            if way != "register":
                d.outputs.append(f"{name}_{output}")
    for i in range(16):
        dsp(d, f"dsp{i}")
        for pin, width in (("D", 25), ("INMODE", 5), ("ALUMODE", 4), ("OPMODE", 7)):
            bits = [d.state() if r.random() < 0.2 else r.choice(["1'b0", "1'b1"]) for _ in range(width)]
            if pin == "ALUMODE":
                bits[:2] = ["1'b0", "1'b0"]  # Vivado refuses illegal constant modes
            if pin == "OPMODE":
                bits = [d.state() for _ in range(width)]
            if pin in ("INMODE", "ALUMODE"):
                d.choices[f"dsp{i}"].setdefault("tied", {})[pin] = [{"1'b0": 0, "1'b1": 1}.get(bit) for bit in reversed(bits)]
            head, rest = d.body[-1 - _find(d.body, f" dsp{i} (")].split(f".{pin}(", 1)
            position = len(d.body) - 1 - _find(d.body, f" dsp{i} (")
            depth, end = 1, 0
            while depth:
                depth += {"(": 1, ")": -1}.get(rest[end], 0)
                end += 1
            d.body[position] = f"{head}.{pin}({{{', '.join(bits)}}}){rest[end:]}"
        # A tie-off cannot be inverted inside the block.
        line = len(d.body) - 1 - _find(d.body, f" dsp{i} (")
        for name, width in (("INMODE", 5), ("ALUMODE", 4), ("OPMODE", 7)):
            old = d.choices[f"dsp{i}"][f"IS_{name}_INVERTED"]
            d.body[line] = d.body[line].replace(f".IS_{name}_INVERTED({old})", f".IS_{name}_INVERTED({width}'h0)")
            d.choices[f"dsp{i}"][f"IS_{name}_INVERTED"] = f"{width}'h0"
    for i, pair in enumerate(read_pads(package_pins.splitlines(), set(BOARDS[d.part]["ports"].values()))):
        for n, pad in enumerate(filter(None, pair)):
            if r.random() < 0.6:
                port, kind = f"pad{i}_{n}", r.choice(["IBUF_IBUFDISABLE", "IBUF_INTERMDISABLE", "IOBUF_INTERMDISABLE"])
                both = kind.startswith("IOBUF")
                d.ports.append(f"{'inout' if both else 'input'} wire {port}")
                d.pins.append(f"set_property -dict {{PACKAGE_PIN {pad['pin']} IOSTANDARD SSTL15}} [get_ports {port}]")
                pins = {"IO" if both else "I": port, "O": d.wire(f"{port}_i"), "IBUFDISABLE": d.state()} | ({"I": d.state(), "T": d.state()} if both else {}) | ({"INTERMDISABLE": d.state()} if "INTERM" in kind else {})
                d.body.append(f'    (* DONT_TOUCH = "TRUE" *) {kind} #(.USE_IBUFDISABLE("TRUE")) {port}_b ({", ".join(f".{k}({v})" for k, v in pins.items())});')
    # Only standards with a reference voltage can switch the input off, so every bank runs at 1.5 V.
    d.write(folder)
    pins = folder / "pins.xdc"
    banks = sorted({pad["bank"] for pair in read_pads(package_pins.splitlines(), set()) for pad in pair if pad})
    pins.write_text(pins.read_text().replace("IOSTANDARD LVCMOS33", "IOSTANDARD LVCMOS15") + "".join(f"set_property INTERNAL_VREF 0.75 [get_iobanks {bank}]\n" for bank in banks))


def _find(body, text):
    """Distance from the end of the last line with text."""
    return next(n for n, line in enumerate(reversed(body)) if text in line)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=Path)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--seeds", type=int, nargs="+", required=True)
    args = parser.parse_args()
    pins = database(args.repository, args.revision, f"{xc7target.PART}/package_pins.csv", xc7target.family())
    args.run.mkdir(exist_ok=True)
    for seed in args.seeds:
        generate(args.run / f"packing-{seed}", seed, pins)


if __name__ == "__main__":
    main()
