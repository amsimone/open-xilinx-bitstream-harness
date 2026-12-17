#!/usr/bin/env python3
"""Build nextpnr PHASER site metadata after comparing independent regions."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import xc7target


SITES = {
    "PHASER_IN_PHY": ("PHASER_IN_PHY_X1Y0", "PHASER_IN_PHY_X1Y4"),
    "PHASER_REF": ("PHASER_REF_X1Y0", "PHASER_REF_X1Y1"),
}


def native_rows(path):
    grouped = defaultdict(set)
    with path.open() as stream:
        for line in stream:
            site, kind, *fields = line.rstrip("\n").split("\t")
            if kind not in ("SITE", "BEL", "PIP"):
                raise ValueError(f"Unexpected PHASER topology row {line.rstrip()}")
            row = kind, *fields
            if row in grouped[site]:
                raise ValueError(f"Duplicate PHASER topology row {line.rstrip()}")
            grouped[site].add(row)
    return grouped


def nextpnr_metadata(rows):
    bels, pins, pips = {}, {}, []
    for kind, *fields in sorted(rows):
        if kind == "BEL":
            bel, bel_type, bel_class, pin, direction, wire = fields
            item = bels.setdefault(bel, {"type": bel_type, "class": bel_class, "pins": {}})
            if item["type"] != bel_type or item["class"] != bel_class or pin in item["pins"]:
                raise ValueError(f"Conflicting PHASER BEL description at {bel}/{pin}")
            item["pins"][pin] = {"dir": direction, "wire": wire}
        elif kind == "PIP":
            bel, source, sink = fields
            if source not in bels[bel]["pins"] or sink not in bels[bel]["pins"]:
                raise ValueError(f"Undefined PHASER site PIP pins at {bel}/{source}/{sink}")
            pips.append({"bel": bel, "from_pin": source, "to_pin": sink})
        else:
            pin, direction, wire = fields
            if pin in pins:
                raise ValueError(f"Conflicting PHASER site port {pin}")
            pins[pin] = {"dir": direction, "primary": pin, "wire": wire}
    return {"bels": bels, "pins": pins, "pips": pips}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("topology", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--database", type=Path, default=xc7target.database(Path.home() / "openxc7"))
    args = parser.parse_args()
    grouped = native_rows(args.topology)
    if set(grouped) != {site for sites in SITES.values() for site in sites}:
        raise ValueError("Expected topology from exactly the four designated Basys 3 PHASER sites")
    args.output.mkdir(parents=True)
    for site_type, (lower, upper) in SITES.items():
        if not grouped[lower] or grouped[lower] != grouped[upper]:
            raise ValueError(f"The measured PHASER topology differs between {lower} and {upper}")
        metadata = nextpnr_metadata(grouped[lower])
        filename = f"site_type_{site_type}.json"
        upstream = json.loads((args.database / filename).read_text())["site_pins"]
        if any(name not in metadata["pins"] or not metadata["pins"][name]["dir"].startswith(pin["direction"])
               for name, pin in upstream.items()):
            raise ValueError(f"The native topology disagrees with the upstream site pins for {site_type}")
        (args.output / filename).write_text(json.dumps({site_type: metadata}, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
