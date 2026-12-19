#!/usr/bin/env python3
"""Verify the PHASER_IN_PHY mode bit at all eight Basys 3 PHASER_IN sites.

`vivado/phaser_in_phy_mode.tcl` writes each fixture twice: as built with PHASER_IN_PHY, and with the cell replaced by a
plain PHASER_IN at the same site, with the same settings, nets and preserved routes. The PHY-only pins (BURSTPENDINGPHY,
ENCALIBPHY, RANKSELPHY and RSTDQSFIND) are tied off in the fixtures and have no plain equivalent.

At every site the swap must clear exactly one position outside the explained background, in the site's word of minor
0x1c at bit 24, and the upper region must repeat the lower word for the same site index. The other changes are the
PHY-only pin tie-offs; they are listed but not claimed.
"""

import argparse
import csv
import json
from pathlib import Path

from lut_bank import PART, digest
from slicem_wide_ram import read_stream
import xc7target

REGIONS = {"lower": 0x00400000, "upper": 0x00000000}
MINOR = 0x1C
BIT = 24


def name(coord):
    frame, word, bit = coord
    return f"{frame}_{word:03d}_{bit:02d}"


def verify(run, background, toolchain):
    part = xc7target.database(toolchain) / PART / "part.yaml"
    pending = set()
    for group in json.loads(background.read_text())["groups"].values():
        pending |= set(group["unresolved_positions"])
    with (run / "sites.tsv").open() as source:
        sites = {row["case"]: row for row in csv.DictReader(source, delimiter="\t")}
    if sorted(sites) != [f"{region}{index}" for region in sorted(REGIONS) for index in range(4)]:
        raise ValueError("Expected the four PHASER_IN sites of both clock regions")
    cases, words = {}, {}
    for case, row in sorted(sites.items()):
        region, index = case[:-1], int(case[-1])
        if row["site"] != f"PHASER_IN_PHY_X1Y{index + 4 * (region == 'upper')}":
            raise ValueError(f"{case} is at {row['site']}")
        images = {variant: run / f"{case}-{variant}.bit" for variant in ("phy", "plain")}
        phy, plain = (set(map(name, read_stream(toolchain, part, path))) for path in images.values())
        delta = {coord: int(coord in plain) for coord in sorted(phy ^ plain)}
        claimed = [coord for coord in delta if coord in pending]
        frame = f"{REGIONS[region] | 0x1500 | MINOR:08x}"
        if (len(claimed) != 1 or delta[claimed[0]] != 0 or not claimed[0].startswith(frame + "_")
                or not claimed[0].endswith(f"_{BIT:02d}")):
            raise ValueError(f"{case} does not clear one PHY mode bit: {claimed}")
        words[case] = int(claimed[0].split("_")[1])
        cases[case] = {
            "site": row["site"],
            "checkpoint": row["checkpoint"],
            "checkpoint_sha256": digest(Path(row["checkpoint"])),
            "phy_bitstream_sha256": digest(images["phy"]),
            "plain_bitstream_sha256": digest(images["plain"]),
            "unconnected_phy_only_pins": row["skipped_pins"],
            "complete_signed_delta": delta,
            "phy_mode_position": claimed[0],
            "tie_off_changes": {coord: value for coord, value in delta.items() if coord not in pending},
        }
    for index in range(4):
        if words[f"lower{index}"] != words[f"upper{index}"]:
            raise ValueError(f"Site {index} uses word {words[f'lower{index}']} below and {words[f'upper{index}']} above")
    masks = {}
    for index in range(4):
        word = str(words[f"lower{index}"])
        masks[word] = f"{int(masks.get(word, '0'), 16) | 1 << BIT:08x}"
    return {
        "part": PART,
        "status": "controlled-phaser-in-phy-mode-verified",
        "scope": "PHASER_IN_PHY against plain PHASER_IN at the same site with the same settings, nets and preserved routes",
        "role": "Set when the PHASER_IN site runs as PHASER_IN_PHY, clear for plain PHASER_IN",
        "evidence_level": "Controlled native primitive swap at all eight sites with complete signed frame comparisons",
        "background_sha256": digest(background),
        "sites": cases,
        "controlled_frame_masks": [{
            "frame_ranges": [{"first": f"{base | 0x1500 | MINOR:08x}", "frames": 1} for base in REGIONS.values()],
            "word_masks": masks,
        }],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run", type=Path, help="directory written by phaser_in_phy_mode.tcl")
    parser.add_argument("background", type=Path, help="basys3-clock-probe-unresolved-background.json")
    parser.add_argument("output", type=Path)
    parser.add_argument("--toolchain", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    record = verify(args.run, args.background, args.toolchain)
    args.output.write_text(json.dumps(record, indent=1, sort_keys=True) + "\n")
    print(json.dumps({case: entry["phy_mode_position"] for case, entry in record["sites"].items()}, indent=1))


if __name__ == "__main__":
    main()
