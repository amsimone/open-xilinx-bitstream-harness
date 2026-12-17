#!/usr/bin/env python3
"""Generate fixed-site LUT6 banks and coded INIT patterns."""

import argparse
from collections import defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path
from random import Random

from prjxray.db import Database
from prjxray.grid_types import BlockType
import xc7target


PART = xc7target.PART
BELS = ("A6LUT", "B6LUT", "C6LUT", "D6LUT")
ROLE_BITS = 64
SLOTS = 8
PLANES = (ROLE_BITS * SLOTS).bit_length()
PIN_MAP = "I0:A1 I1:A2 I2:A3 I3:A4 I4:A5 I5:A6"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def patterns(seed):
    cases = {"zero": [0] * SLOTS}
    for plane in range(PLANES):
        cases[f"plane_{plane:02d}"] = [
            sum(1 << index for index in range(ROLE_BITS)
                if (slot * ROLE_BITS + index + 1) & (1 << plane))
            for slot in range(SLOTS)
        ]
    random = Random(seed)
    cases["held_out"] = [random.getrandbits(ROLE_BITS) for _ in range(SLOTS)]
    return cases


def physical_sites(database, metadata):
    with metadata.open() as source:
        vivado = {row["site"] for row in csv.DictReader(source, delimiter="\t")
                  if row["site_type"] in {"SLICEL", "SLICEM"} and row["prohibit"] == "0"}
    grid = database.grid()
    sites = []
    for tile in grid.tiles():
        info = grid.gridinfo_at_tilename(tile)
        if not info.tile_type.startswith(("CLBLL_", "CLBLM_")):
            continue
        geometry = info.bits[BlockType.CLB_IO_CLK]
        for site in sorted(info.sites.keys() & vivado):
            sites.append((site, tile, info.tile_type, geometry.base_address >> 17))
    if {site for site, _, _, _ in sites} != vivado:
        raise ValueError("The Vivado-visible slice inventory disagrees with the X-Ray tile grid")
    return sorted(sites, key=lambda row: (row[3], row[2], row[1], row[0]))


def write_design(path, count):
    with path.open("x") as stream:
        stream.write("""module lut_bank(input wire clk, input wire switch0,
                input wire switch1, output wire led);
    (* KEEP = "true" *) reg [5:0] state = 6'h2a;
    always @(posedge clk)
        state <= {state[4:0], state[5] ^ state[4] ^ switch0};
    wire first;
    assign led = first ^ switch1;
""")
        for number in range(count):
            output = "first" if number == 0 else ""
            stream.write(f"""    (* DONT_TOUCH = "true" *)
    LUT6 #(.INIT(64'h6985e27a3b4dc196)) lut_{number:05d} (
        .I0(state[0]), .I1(state[1]), .I2(state[2]),
        .I3(state[3]), .I4(state[4]), .I5(state[5]), .O({output})
    );
""")
        stream.write("endmodule\n")


def generate(args):
    root = xc7target.database(args.openxc7)
    sites = physical_sites(Database(str(root), PART), args.sites)
    grouped = defaultdict(list)
    for site, tile, tile_type, row in sites:
        grouped[(tile_type, row)].append((site, tile, tile_type, row))
    if args.pilot:
        selected_tiles = {variants[0][1] for variants in grouped.values()}
        batches = [[entry for entry in sites if entry[1] in selected_tiles]]
    else:
        batches = [sites[start:start + args.batch_size] for start in range(0, len(sites), args.batch_size)]
    driver = Path(__file__).with_name("lut_bank_sweep.tcl")
    args.output.mkdir()
    for index, batch in enumerate(batches, 1):
        directory = args.output / f"batch{index:02d}"
        directory.mkdir()
        (directory / driver.name).write_bytes(driver.read_bytes())
        placements = directory / "placements.tsv"
        with placements.open("x", newline="") as stream:
            writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
            writer.writerow(("cell", "site", "bel", "tile", "tile_type", "configuration_row"))
            for site_index, (site, tile, tile_type, row) in enumerate(batch):
                for bel_index, bel in enumerate(BELS):
                    name = f"lut_{4 * site_index + bel_index:05d}"
                    writer.writerow((name, site, bel, tile, tile_type, row))
        write_design(directory / "lut_bank.v", len(batch) * len(BELS))
        seed = args.seed + index
        pattern_file = directory / "patterns.tsv"
        pattern_file.write_text("case\tslot\tinit\n" + "".join(
            f"{name}\t{slot}\t64'h{value:016x}\n"
            for name, values in patterns(seed).items() for slot, value in enumerate(values)
        ))
        description = {
            "part": PART, "sites": len(batch), "luts": len(batch) * len(BELS),
            "positions": len(batch) * len(BELS) * ROLE_BITS, "pin_map": PIN_MAP, "seed": seed,
            "placements_sha256": digest(placements), "patterns_sha256": digest(pattern_file),
            "source_sha256": digest(directory / "lut_bank.v"),
            "vivado_site_inventory_sha256": digest(args.sites),
            "driver_sha256": digest(directory / driver.name),
            "pilot": args.pilot,
        }
        (directory / "requested.json").write_text(json.dumps(description, indent=2, sort_keys=True) + "\n")
        print(f"{directory}: {description['luts']} LUTs, {description['positions']} positions")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sites", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--batch-size", type=int, default=900)
    parser.add_argument("--seed", type=int, default=100)
    args = parser.parse_args()
    if args.batch_size < 1:
        parser.error("Batch size must be positive")
    generate(args)


if __name__ == "__main__":
    main()
