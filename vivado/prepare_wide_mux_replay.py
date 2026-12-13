#!/usr/bin/env python3
"""Apply wide-mux placement during Vivado synthesis of a FASM replay."""

from collections import Counter
from pathlib import Path
import re


CELL = re.compile(
    r'(?ms)(^  \(\* KEEP, DONT_TOUCH, BEL = "([^"]+)") \*\)\n'
    r'(  (LUT6|LUT6_2|MUXF7|MUXF8) #\(.*?^  \) )([\w$]+) \((.*?^  \);)'
)
LOCATION = re.compile(r'set_property LOC (\w+) \[get_cells \*([\w$]+)\]')
PLACEMENT = re.compile(r'set_property (?:LOC|BEL) \w+ \[get_cells \*([\w$]+)\]')
MUX_INPUT = re.compile(r'\.I[01]\(([\w$]+)\)')
O5 = re.compile(r'(?m)^\.O5\(([\w$]+)\),\n')
O6 = re.compile(r'(?m)^\.O6\(([\w$]+)\)')
OUTPUT = re.compile(r'(?m)^\.O\(([\w$]+)\)')


def main():
    netlist = Path("replay.v")
    source = netlist.read_text()
    cells = list(CELL.finditer(source))
    mux_inputs = {pin[1] for cell in cells if cell[4] == "MUXF7" for pin in MUX_INPUT.finditer(cell[6])}
    if not mux_inputs:
        return

    constraints = Path("replay.tcl")
    lines = constraints.read_text().splitlines(keepends=True)
    sites = {match[2]: match[1] for line in lines if (match := LOCATION.fullmatch(line.strip()))}
    references = Counter(re.findall(r'\b[\w$]+\b', source))
    assigned = {}

    def early_placement(match):
        attributes, bel, declaration, kind, name, ports = match.groups()
        if kind in {"LUT6", "LUT6_2"}:
            pin = (O6 if kind == "LUT6_2" else OUTPUT).search(ports)
            if pin is None or pin[1] not in mux_inputs:
                return match[0]
            unused = O5.search(ports)
            if kind == "LUT6_2" and unused and references[unused[1]] == 2:
                ports = ports[:unused.start()] + ports[unused.end():]
                ports = ports.replace(".O6(", ".O(", 1)
                declaration = declaration.replace("LUT6_2 #(", "LUT6 #(", 1)
        if name not in sites:
            raise ValueError(f"Missing replay site for wide-mux cell {name}")
        site = sites[name]
        assigned[name] = site, bel
        return f'{attributes}, LOC = "{site}" *)\n{declaration}{name} ({ports}'

    updated = CELL.sub(early_placement, source)
    kept = [line for line in lines if not ((match := PLACEMENT.fullmatch(line.strip())) and match[1] in assigned)]
    netlist.write_text(updated)
    constraints.write_text("".join(kept))
    placement = [f"{name}\t{site}\t{bel}\n" for name, (site, bel) in sorted(assigned.items())]
    Path("wide-mux-placements.tsv").write_text("cell\tsite\tbel\n" + "".join(placement))


if __name__ == "__main__":
    main()
