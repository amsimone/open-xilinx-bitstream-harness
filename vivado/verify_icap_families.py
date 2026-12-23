#!/usr/bin/env python3
"""Compare the ICAPE2 site fields of other 7-series parts with the Basys 3 record.

The run holds one directory per part with the output of icap_family_probe.tcl.
"""

import argparse
import json
from pathlib import Path
import subprocess

from compare_fasm_replay import route_counts
from slicem_wide_ram import digest, json_text, read_stream
from verify_icap_sites import SITES, control_register, provenance
import xc7target

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=Path)
    parser.add_argument("record", type=Path, help="basys3-icap-sites.json")
    parser.add_argument("--grids", type=Path, required=True,
                        help="Project X-Ray database whose tile grids cover the center tile of every part, such as 8d6875c")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    record = json.loads(args.record.read_text())
    # The Basys 3 tile starts at frame 00400900, word 0.
    expected = {site: sorted(f"{int(key[:8], 16) - 0x00400900}_{int(key[9:12]) * 32 + int(key[13:])}"
                             for key in record["source_fields"][f"{site}.ICAP.IN_USE"]) for site in SITES}
    registers = {case["site"]: case["control_register_0"] for case in record["held_out_cases"].values()}
    parts = {}
    for folder in sorted(path for path in args.run.iterdir() if path.is_dir()):
        layout = xc7target.part_yaml(args.openxc7, folder.name)
        grid = json.loads((args.grids / xc7target.family(folder.name) / xc7target.fabric(args.openxc7, folder.name) / "tilegrid.json").read_text())
        (tile, block), = [(name, tile["bits"]["CLB_IO_CLK"]) for name, tile in grid.items() if tile["type"] == "CFG_CENTER_MID"]
        first = int(block["baseaddr"], 16)
        sites = {}
        for site in SITES:
            stream = folder / f"{site}.bit"
            found = sorted(f"{int(f, 16) - first}_{(w - block['offset']) * 32 + b}" for f, w, b in read_stream(args.openxc7, layout, stream)
                           if first + 26 <= int(f, 16) < first + 30 and block["offset"] <= w < block["offset"] + block["words"])
            if found != expected[site] or control_register(stream) != registers[site]:
                raise ValueError(f"{folder.name} {site} differs from the Basys 3 record: {found}")
            sites[site] = {"tile_positions": found, "control_register_0": registers[site], "bitstream_sha256": digest(stream),
                           "route_counts": route_counts(folder / f"{site}-route.rpt")}
        parts[folder.name] = {"tile": tile, "sites": sites, **provenance(args.openxc7, layout)}
    print(json_text({"status": "icap-site-fields-match-across-parts", "vivado": "2026.2", "vivado_build": "6713330",
                     "record_sha256": digest(args.record), "grid_database": subprocess.check_output(["git", "-C", args.grids, "rev-parse", "HEAD"], text=True).strip(), "parts": parts,
                     "drivers_sha256": {name: digest(HERE / name) for name in
                                        ("icap_family_probe.tcl", "icap_family_probe.v", "verify_icap_families.py")}}), end="")


if __name__ == "__main__":
    main()
