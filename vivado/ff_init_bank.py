#!/usr/bin/env python3
"""Generate fixed-site FDRE banks for INIT and slice clock polarity tests."""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
from random import Random

from prjxray.db import Database

from lut_bank import PART, digest, physical_sites
import xc7target


BELS = tuple(f"{letter}{suffix}" for letter in "ABCD" for suffix in ("FF", "5FF"))
FF_SLOTS = 2 * len(BELS)
PLANES = FF_SLOTS.bit_length()


def slot(site, bel):
    x = int(site.removeprefix("SLICE_X").split("Y")[0])
    return (x % 2) * len(BELS) + BELS.index(bel)


def patterns(seed):
    cases = {"zero": [(0, 0)] * FF_SLOTS}
    for plane in range(PLANES):
        cases[f"init_{plane:02d}"] = [(((index + 1) >> plane) & 1, 0) for index in range(FF_SLOTS)]
    cases["clock_even"] = [(0, int(index < len(BELS))) for index in range(FF_SLOTS)]
    cases["clock_odd"] = [(0, int(index >= len(BELS))) for index in range(FF_SLOTS)]
    random = Random(seed)
    cases["held_out"] = [(random.randrange(2), int(index < len(BELS))) for index in range(FF_SLOTS)]
    return cases


def write_design(path, count):
    with path.open("x") as stream:
        stream.write("""module ff_bank(input wire clk, input wire switch0,
               input wire switch1, output wire led);
    wire first;
    assign led = first ^ switch1;
""")
        for number in range(count):
            output = "first" if number == 0 else ""
            stream.write(f"""    (* DONT_TOUCH = "true" *)
    FDRE #(.INIT(1'b0)) tested_{number:05d} (
        .C(clk), .CE(1'b1), .D(1'b0), .R(switch0), .Q({output})
    );
""")
        stream.write("endmodule\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sites", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--batch-size", type=int, default=1360)
    parser.add_argument("--seed", type=int, default=115)
    args = parser.parse_args()
    if args.batch_size < 2 or args.batch_size % 2:
        parser.error("Batch size must be a positive even number of slices")
    root = xc7target.database(args.openxc7)
    sites = physical_sites(Database(str(root), PART), args.sites)
    if args.pilot:
        first_tile = {}
        for _, tile, tile_type, row in sites:
            first_tile.setdefault((tile_type, row), tile)
        selected = set(first_tile.values())
        batches = [[entry for entry in sites if entry[1] in selected]]
    else:
        batches = [sites[start:start + args.batch_size] for start in range(0, len(sites), args.batch_size)]
    args.output.mkdir()
    driver = Path(__file__).with_name("ff_init_bank_sweep.tcl")
    for index, batch in enumerate(batches, 1):
        directory = args.output / f"batch{index:02d}"
        directory.mkdir()
        (directory / driver.name).write_bytes(driver.read_bytes())
        placements = directory / "placements.tsv"
        with placements.open("x", newline="") as stream:
            writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
            writer.writerow(("cell", "site", "bel", "tile", "tile_type", "slot"))
            for number, (site, tile, tile_type, _) in enumerate(batch):
                for bel_index, bel in enumerate(BELS):
                    name = f"tested_{len(BELS) * number + bel_index:05d}"
                    writer.writerow((name, site, bel, tile, tile_type, slot(site, bel)))
        write_design(directory / "ff_bank.v", len(batch) * len(BELS))
        seed = args.seed + index
        cases = directory / "patterns.tsv"
        cases.write_text("case\tslot\tinit\tclock_inverted\n" + "".join(
            f"{name}\t{index_slot}\t{init}\t{inverted}\n"
            for name, values in patterns(seed).items()
            for index_slot, (init, inverted) in enumerate(values)
        ))
        meta = {
            "part": PART, "sites": len(batch), "flip_flops": len(batch) * len(BELS),
            "positions": len(batch) * (len(BELS) + 1), "seed": seed, "pilot": args.pilot,
            "placements_sha256": digest(placements), "patterns_sha256": digest(cases),
            "driver_sha256": digest(directory / driver.name), "source_sha256": digest(directory / "ff_bank.v"),
            "vivado_site_inventory_sha256": digest(args.sites),
        }
        (directory / "requested.json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")
        print(f"{directory}: {meta['flip_flops']} FFs and {meta['positions']} configuration positions")


if __name__ == "__main__":
    main()
