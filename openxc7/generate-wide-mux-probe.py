#!/usr/bin/env python3
"""Generate a Basys 3 fixture with direct and registered F7 and F8 mux outputs."""

import argparse
import json
from pathlib import Path
from random import Random
import re
import xc7target


def verilog(variant):
    rng = Random(variant)
    lines = [
        "module wide_mux_probe(input wire clk, switch0, switch1, output wire [3:0] led);",
        "    reg [15:0] serial_state=16'h1234;",
        "    always @(posedge clk) serial_state <= {serial_state[14:0], serial_state[15] ^ serial_state[10] ^ switch0 ^ switch1};",
        "    wire [47:0] results;",
    ]
    for index in range(48):
        has_f8 = index % 4 < 2
        registered = bool(index % 2)
        label = f"probe_{index}"
        last_lut = 3 if has_f8 else 1
        lines.append(f"    wire [{last_lut}:0] {label}_lut;")
        for position in range(last_lut + 1):
            inputs = ", ".join(f".I{pin}(serial_state[{(pin + position * 2 + index) % 16}])" for pin in range(6))
            lines.append(f"    LUT6 #(.INIT(64'h{rng.getrandbits(64):016x})) {label}_lut_{position} "
                         f"({inputs}, .O({label}_lut[{position}]));")
        output = f"{label}_mux" if registered else f"results[{index}]"
        if registered:
            lines.append(f"    wire {output};")
        f7a_output = f"{label}_a" if has_f8 else output
        f7a = f"{label}_f7a" if has_f8 else f"{label}_f7"
        if has_f8:
            lines.append(f"    wire {label}_a, {label}_b;")
        lines.append(f"    MUXF7 {f7a} (.I0({label}_lut[1]), .I1({label}_lut[0]), "
                     f".S(serial_state[{(index+7)%16}]), .O({f7a_output}));")
        if has_f8:
            lines.append(f"    MUXF7 {label}_f7b (.I0({label}_lut[3]), .I1({label}_lut[2]), "
                         f".S(serial_state[{(index+8)%16}]), .O({label}_b));")
            lines.append(f"    MUXF8 {label}_f8 (.I0({label}_b), .I1({label}_a), "
                         f".S(serial_state[{(index+9)%16}]), .O({output}));")
        if registered:
            lines.append(f"    FDRE {label}_ff (.C(clk), .CE(1'b1), .R(1'b0), .D({output}), .Q(results[{index}]));")
    lines.extend(f"    assign led[{index}] = ^results[{index*12} +: 12];" for index in range(4))
    return "\n".join([*lines, "endmodule", ""])


def coordinates(name):
    return tuple(map(int, re.search(r"X(\d+)Y(\d+)$", name).groups()))


def relocate_left(source, original, toolchain):
    from prjxray.db import Database

    module, = json.loads(original.read_text())["modules"].values()
    bels = {name: cell["attributes"]["NEXTPNR_BEL"] for name, cell in module["cells"].items()
            if re.match(r"^probe_\d+_", name)}
    grid = Database(xc7target.database(toolchain), xc7target.PART).grid()
    by_site = {site: tile for tile in grid.tiles() for site in grid.gridinfo_at_tilename(tile).sites}
    occupied = sorted({by_site[bel.split("/")[0]] for bel in bels.values()}, key=coordinates)

    def distance(tile):
        x, y = coordinates(tile)
        return abs(x - 24), abs(y - 33), x, y

    candidates = sorted((tile for tile in grid.tiles() if tile.startswith("CLBLL_L_")), key=distance)
    chosen = sorted(candidates[:len(occupied)], key=coordinates)
    sites = {}
    for before, after in zip(occupied, chosen, strict=True):
        first, second = (sorted(grid.gridinfo_at_tilename(tile).sites, key=coordinates) for tile in (before, after))
        sites.update(zip(first, second, strict=True))
    for name, original_bel in bels.items():
        if name.endswith("_ff"):
            continue
        site, bel = original_bel.split("/")
        target = f"{sites[site]}/{bel}"
        pattern = rf"(?m)^    ((?:LUT6 #\(.+?\)|MUXF[78]) {re.escape(name)} \()"
        source, count = re.subn(pattern, rf'    (* BEL = "{target}" *) \1', source)
        if count != 1:
            raise ValueError(f"The routed probe cell {name} does not appear in the generated source")
    return source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--variant", type=int, default=189, help="Seed for the LUT truth tables")
    parser.add_argument("--relocate-left-from", type=Path, help="Place the mux clusters from a routed probe in left CLBs")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    source = verilog(args.variant)
    if args.relocate_left_from:
        source = relocate_left(source, args.relocate_left_from, args.openxc7)
    with args.output.open("x") as output:
        output.write(source)


if __name__ == "__main__":
    main()
