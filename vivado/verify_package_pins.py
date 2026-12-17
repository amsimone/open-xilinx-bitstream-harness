#!/usr/bin/env python3
"""Check which vendor-visible sites have a package pin assignment."""

import argparse
from collections import Counter, defaultdict
import csv
from pathlib import Path

from prjxray.db import Database

from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text
import xc7target


def table(path, key, delimiter):
    with path.open() as source:
        rows = list(csv.DictReader(source, delimiter=delimiter))
    by_key = {row[key]: row for row in rows}
    if not rows or "" in by_key or len(rows) != len(by_key):
        raise ValueError(f"Missing or repeated {key} in {path}")
    return by_key


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native_pins", type=Path)
    parser.add_argument("native_sites", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()

    database = xc7target.database(args.openxc7)
    package = database / PART / "package_pins.csv"
    native = table(args.native_pins, "pin", "\t")
    mapped = table(package, "pin", ",")
    sites = table(args.native_sites, "site", "\t")
    connected = {pin: row for pin, row in native.items() if row["site"]}
    if connected.keys() != mapped.keys():
        raise ValueError("Site-connected package pins differ between Vivado and Project X-Ray")
    for pin, route in connected.items():
        expected = mapped[pin]
        if ((route["function"], route["site"], route["tiles"]) != (expected["pin_function"], expected["site"], expected["tile"])
                or sites[route["site"]]["site_type"] != route["site_type"]):
            raise ValueError(f"Package pin assignment differs at {pin}")

    grid = Database(database, PART).grid()
    channels = {site: tile for tile in grid.tiles() if tile.startswith("GTP_CHANNEL_")
                for site, kind in grid.gridinfo_at_tilename(tile).sites.items() if kind == "GTPE2_CHANNEL"}
    native_channels = {site for site, row in sites.items() if row["site_type"] == "GTPE2_CHANNEL"}
    if channels.keys() != native_channels:
        raise ValueError("The two databases disagree on visible GTP channel sites")
    package_by_tile = defaultdict(list)
    for pin, row in sorted(connected.items()):
        if row["tiles"].startswith(("GTP_CHANNEL_", "GTP_COMMON_")):
            package_by_tile[row["tiles"]].append({"pin": pin, "function": row["function"]})

    report = {**TOOL, "status": "package-pin-inventory-corroborated",
              "scope": "Vivado package connectivity and native GTP channel sites",
              "native_pins": len(native), "site_connected_pins": len(connected),
              "pins_without_site_by_function": Counter(row["function"] for row in native.values() if not row["site"]),
              "gtp_channels": {site: {"tile": tile, "package_pins": package_by_tile.get(tile, [])}
                               for site, tile in sorted(channels.items())},
              "gtp_common_package_pins": {tile: pins for tile, pins in package_by_tile.items() if tile.startswith("GTP_COMMON_")},
              "native_pin_table_sha256": digest(args.native_pins), "native_site_table_sha256": digest(args.native_sites),
              "prjxray_pin_table_sha256": digest(package), "verifier_sha256": digest(Path(__file__)),
              "native_driver_sha256": digest(Path(__file__).with_name("inventory_package_pins.tcl"))}
    print(json_text(report), end="")


if __name__ == "__main__":
    main()
