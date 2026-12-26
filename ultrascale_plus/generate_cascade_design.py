#!/usr/bin/env python3
"""Write a design in which BUFGCTRL cells feed each other: <seed> <grid.json> <output folder>

The eight BUFGCTRL of a clock tile form a ring, and each input can take the output of the cell before or after it. Every tile gets one
chain of two to six cells with a random start, direction and input, random inversions and random constants on the control pins.
Output: design.v and regions.tcl, which build_design.tcl reads.
"""

import json
from pathlib import Path
import random
import sys

from generate_clock_design import STARTUP

PINS = ("CE0", "CE1", "S0", "S1", "IGNORE0", "IGNORE1")


def main():
    seed, grid, folder = sys.argv[1], json.loads(Path(sys.argv[2]).read_text()), Path(sys.argv[3])
    r = random.Random(f"cascade {seed}")
    lines, places, count = [], [], 0
    for name, tile in sorted(grid.items()):
        sites = sorted((site for site, kind in tile["sites"].items() if kind == "BUFGCTRL"), key=lambda site: int(site.rsplit("Y", 1)[1]))
        if tile["type"] != "CMT_L" or len(sites) != 8:
            continue
        start, step, before = r.randrange(8), r.choice((-1, 1)), "f[0]"
        for j in range(r.randrange(2, 7)):
            pin = r.randrange(2)
            settings = [f".IS_{p}_INVERTED(1'b{r.randrange(2)})" for p in PINS + ("I0", "I1")] + [f".INIT_OUT({r.randrange(2)})"]
            ports = [f".I{pin}({before})", f".I{1 - pin}(f[1])", f".O(c{count})"] + [f".{p}({r.choice(('1' + chr(39) + 'b0', '1' + chr(39) + 'b1', 'f[2]'))})" for p in PINS]
            lines.append(f'  wire c{count};\n  (* DONT_TOUCH = "yes" *) BUFGCTRL #({", ".join(settings)}) b{count} ({", ".join(ports)});')
            places.append(f"set_property LOC {sites[(start + step * j) % 8]} [get_cells b{count}]")
            before, count = f"c{count}", count + 1
        lines.append(f'  (* DONT_TOUCH = "yes" *) FDRE q{count} (.C({before}), .CE(1\'b1), .R(1\'b0), .D(f[0]));')
    flops = [f'  (* DONT_TOUCH = "yes" *) FDRE f{i} (.C(main), .CE(1\'b1), .R(1\'b0), .D({"~f[2]" if i == 0 else f"f[{i - 1}]"}), .Q(f[{i}]));' for i in range(3)]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "design.v").write_text("\n".join(["module top;", "  wire main; wire [2:0] f;", STARTUP.rstrip(), *flops, *lines, "endmodule", ""]))
    (folder / "regions.tcl").write_text("\n".join(places) + "\n")
    print(count, "BUFGCTRL cells")


if __name__ == "__main__":
    main()
