#!/usr/bin/env python3
"""Compare the measured site-local PHASER input presence profile across clock regions."""

import argparse
from collections import defaultdict
import csv
from functools import partial
import json
from pathlib import Path
import re

from prjxray.db import Database

from compare_fasm_replay import route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
import xc7target


PIP = re.compile(r"([^/]+)/([^.]+)\.(.+?)(<<->>|<->|->>|->)(.+)")


def removed_route_positions(work, region, grid, site):
    before, after = (set((work / f"{region}-{state}-pips.txt").read_text().splitlines())
                     for state in ("reference", "removed"))
    owners = defaultdict(set)
    for pip in sorted(before - after):
        match = PIP.fullmatch(pip)
        if match is None:
            raise ValueError(f"Unexpected native PIP syntax {pip}")
        tile, kind, source, direction, sink = match.groups()
        info = grid.gridinfo_at_tilename(tile)
        if not info.bits:
            continue
        candidates = [f"{kind}.{sink}.{source}"]
        if direction.startswith("<"):
            candidates.append(f"{kind}.{source}.{sink}")
        segbits = grid.get_tile_segbits_at_tilename(tile)
        for candidate in candidates:
            try:
                bits = list(segbits.feature_to_bits(info.bits, candidate))
            except KeyError:
                continue
            for _, bit in bits:
                coord = f"{bit.word_column:08x}_{bit.word_bit // 32:03d}_{bit.word_bit % 32:02d}"
                if coord in site and bit.isset:
                    owners[coord].add(pip)
    return {coord: sorted(pips) for coord, pips in sorted(owners.items())}


def comparison(work, region, baseline, column, words, read, expected_count=38):
    image = work / f"{region}-removed.bit"
    difference = changes(read(baseline), read(image))
    site = {coord: value for coord, value in difference.items()
            if int(coord[0], 16) & ~0x7f == column and coord[1] in words}
    if (expected_count is not None and len(site) != expected_count) or any(site.values()):
        raise ValueError(f"The {region} PHASER site-local profile does not clear its {expected_count} measured positions")
    with (work / f"{region}-other-route-changes.tsv").open() as stream:
        alterations = {row["net"] for row in csv.DictReader(stream, delimiter="\t")}
    if any(not name.startswith(("GND_", "VCC_")) for name in alterations):
        raise ValueError(f"Nonconstant routes outside the PHASER replacement changed in {region}")
    route_report = work / f"{region}-removed-route.rpt"
    return to_absolute(site), {"complete_signed_delta": to_absolute(difference),
                               "reference_sha256": digest(baseline), "removed_sha256": digest(image),
                               "routes": route_counts(route_report), "other_route_changes": sorted(alterations)}


def site_attribution(args, grid, read, words, plan):
    """Compare the source residual after interconnect attribution with the accepted source-0 residual."""
    source = json.loads(args.source_zero_record.read_text())
    if (source["part"] != PART or source["source_index"] != 0
            or source["status"] != "controlled-phaser-input-presence-profile-transferred"):
        raise ValueError("Expected the accepted Basys 3 PHASER input source-0 presence profile")
    shift = words[0] - source["site_data_words"][0]
    regions = {}
    for name, reference, column in (("lower", args.lower_reference, 0x401500), ("upper", args.upper_reference, 0x1500)):
        delta, evidence = comparison(args.work, name, reference, column, words, read, expected_count=None)
        predicted = plan["site_local_deltas"][name]
        routing = removed_route_positions(args.work, name, grid, delta)
        residual = {key: value for key, value in delta.items() if key not in routing}
        expected = {}
        for key in source["regions"][name]["unassigned_presence_positions"]:
            frame, word, bit = key.split("_")
            expected[f"{frame}_{int(word) + shift:03d}_{bit}"] = 0
        if residual != expected:
            raise ValueError(f"The {name} residual differs from the translated source-0 presence positions")
        regions[name] = {**evidence, "site_local_signed_delta": delta, "removed_routing_assignments": routing,
                         "presence_residual": sorted(residual),
                         "direct_prediction": {"matched": delta == predicted,
                                               "predicted_only": sorted(predicted.keys() - delta.keys()),
                                               "observed_only": sorted(delta.keys() - predicted.keys())}}
    return {**TOOL, "status": "phaser-input-presence-residual-transferred", "source_index": args.source,
            "scope": ("PHASER input source 1 presence residual in both regions after attributing the removed "
                      "interconnect switches. The direct translation of the complete source-0 word profile failed "
                      "because the interconnect differs at this site"),
            "comparison_dependency": "Project X-Ray segbits attribute the removed interconnect switches",
            "site_data_words": list(words), "word_shift_from_source_0": shift,
            "source_zero_record_sha256": digest(args.source_zero_record),
            "predictions_sha256": digest(args.predictions), "regions": regions,
            "individual_roles": "Pending for residual positions without separate setting evidence"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "lower_reference", "upper_reference", "predictions"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--source", type=int, choices=(0, 1), default=0)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--source-zero-record", type=Path,
                        help="compare the residual after interconnect attribution with this accepted source-0 record")
    args = parser.parse_args()
    database = xc7target.database(args.openxc7)
    grid = Database(str(database), PART).grid()
    read = partial(read_stream, args.openxc7, database / PART / "part.yaml")
    first_word = 37 + 7 * args.source
    words = range(first_word, first_word + 3)
    plan = json.loads(args.predictions.read_text())
    if args.source_zero_record is not None:
        print(json_text(site_attribution(args, grid, read, words, plan)), end="")
        return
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
        routing = removed_route_positions(args.work, name, grid, delta)
        remainder = sorted(delta.keys() - routing.keys())
        if args.source == 0 and len(remainder) != 12:
            raise ValueError(f"The {name} source-zero profile differs after removing the interconnect assignments")
        regions[name] = {**evidence, "site_local_signed_delta": delta, "removed_routing_assignments": routing,
                         "unassigned_presence_positions": remainder}
    result = {**TOOL, "status": "controlled-phaser-input-presence-profile-transferred", "source_index": args.source,
              "scope": "PHASER input presence and interconnect sharing the same frame words, with regional clock load moved to the system clock",
              "site_data_words": list(words), "predictions_sha256": digest(args.predictions), "regions": regions,
              "individual_roles": "Pending for profile positions without separate setting or routing evidence"}
    print(json_text(result), end="")


if __name__ == "__main__":
    main()
