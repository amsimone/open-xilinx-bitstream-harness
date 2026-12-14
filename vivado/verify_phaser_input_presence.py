#!/usr/bin/env python3
"""Compare the measured site-local PHASER input presence profile across clock regions."""

import argparse
import csv
from functools import partial
import json
from pathlib import Path

from compare_fasm_replay import route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute


def comparison(work, region, baseline, column, words, read):
    image = work / f"{region}-removed.bit"
    difference = changes(read(baseline), read(image))
    site = {coord: value for coord, value in difference.items()
            if int(coord[0], 16) & ~0x7f == column and coord[1] in words}
    if len(site) != 38 or any(site.values()):
        raise ValueError(f"The {region} PHASER site-local profile does not clear its 38 measured positions")
    with (work / f"{region}-other-route-changes.tsv").open() as stream:
        alterations = {row["net"] for row in csv.DictReader(stream, delimiter="\t")}
    if any(not name.startswith(("GND_", "VCC_")) for name in alterations):
        raise ValueError(f"Nonconstant routes outside the PHASER replacement changed in {region}")
    route_report = work / f"{region}-removed-route.rpt"
    return to_absolute(site), {"complete_signed_delta": to_absolute(difference),
                               "reference_sha256": digest(baseline), "removed_sha256": digest(image),
                               "routes": route_counts(route_report), "other_route_changes": sorted(alterations)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "lower_reference", "upper_reference", "predictions"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--source", type=int, choices=(0, 1), default=0)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    read = partial(read_stream, args.openxc7, args.openxc7 / "share/prjxray-db/artix7" / PART / "part.yaml")
    first_word = 37 + 7 * args.source
    words = range(first_word, first_word + 3)
    plan = json.loads(args.predictions.read_text())
    regions = {}
    for name, reference, column in (("lower", args.lower_reference, 0x401500), ("upper", args.upper_reference, 0x1500)):
        delta, evidence = comparison(args.work, name, reference, column, words, read)
        if args.source == 0:
            expected = plan["upper_predicted_site_word_signed_delta"] if name == "upper" else {
                key: value for key, value in plan["lower_complete_signed_delta"].items()
                if int(key[:8], 16) & ~0x7f == column and int(key.split("_")[1]) in words}
        else:
            expected = plan["site_local_deltas"][name]
        if delta != expected:
            raise ValueError(f"The {name} site-local PHASER presence delta differs from the sealed prediction")
        regions[name] = {**evidence, "site_local_signed_delta": delta}
    result = {**TOOL, "status": "controlled-phaser-input-presence-profile-transferred", "source_index": args.source,
              "scope": "Site-local PHASER input configuration with regional clock load moved to the system clock",
              "site_data_words": list(words), "predictions_sha256": digest(args.predictions), "regions": regions,
              "individual_roles": "Pending for profile positions without separate setting or routing evidence"}
    print(json_text(result), end="")


if __name__ == "__main__":
    main()
