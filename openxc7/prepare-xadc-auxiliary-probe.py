#!/usr/bin/env python3
"""Prepare the tested Basys 3 XADC auxiliary pad netlist and router endpoints."""

import argparse
import csv
import json
from pathlib import Path
import re

from prjxray_corrections import PART


def prepare(netlist, pins, channel, directory):
    design = json.loads(netlist.read_text())
    top = design["modules"]["xadc_register_probe"]
    monitors = [cell for cell in top["cells"].values() if cell["type"] == "XADC"]
    if len(monitors) != 1:
        raise ValueError("The auxiliary fixture must contain one XADC")
    monitor = monitors[0]
    terminals = []
    for pin in ("VP", "VN"):
        if monitor["connections"].get(pin) not in (None, [], ["0"]):
            raise ValueError(f"The auxiliary fixture must leave {pin} unused")
        monitor["connections"].pop(pin, None)
        monitor["port_directions"].pop(pin, None)
    for side, index in (("P", 0), ("N", 1)):
        name = f"VAUX{side}"
        vector = monitor["connections"][name]
        if (len(vector) != 16 or not isinstance(vector[channel], int)
                or any(net not in ("0", "x") for lane, net in enumerate(vector) if lane != channel)):
            raise ValueError(f"The {name} vector must connect only channel {channel}")
        pads = [row for row in pins if re.search(rf"_AD{channel}{side}_", row["pin_function"])]
        if len(pads) != 1 or not pads[0]["tile"].startswith("RIOB33_"):
            raise ValueError(f"Missing a unique RIOB33 pad for VAUX{side} channel {channel}")
        pad, = pads
        port = f"{name}{channel}"
        monitor["connections"][port] = [vector[channel]]
        monitor["port_directions"][port] = "input"
        monitor["connections"].pop(name)
        monitor["port_directions"].pop(name)
        terminals.append((pad["site"], port, f"{pad['tile']}/IOB_PADOUT{index}"))
    directory.mkdir()
    (directory / "auxiliary.json").write_text(json.dumps(design) + "\n")
    (directory / "sources.tsv").write_text("".join("\t".join(row) + "\n" for row in terminals))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("netlist", type=Path)
    parser.add_argument("database", type=Path, help="Project X-Ray artix7 database")
    parser.add_argument("channel", type=int, choices=(6, 7, 15))
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with (args.database / PART / "package_pins.csv").open() as stream:
        pins = list(csv.DictReader(stream))
    prepare(args.netlist, pins, args.channel, args.output)


if __name__ == "__main__":
    main()
