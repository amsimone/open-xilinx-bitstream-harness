#!/usr/bin/env python3
"""Compare Vivado routing choices with named Project X-Ray features."""

import argparse
from collections import Counter, defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess

from prjxray.db import Database
import xc7target


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def build_choices(builds):
    choices = defaultdict(set)
    for build in builds:
        with (build / "feature-ledger.tsv").open() as source:
            for row in csv.DictReader(source, delimiter="\t"):
                if row["index"] != "0":
                    continue
                _, name = row["feature"].split(".", 1)
                choices[f"{row['tile_type']}.{name}"].add(row["feature"])
    return choices


def replay_choices(pairs):
    choices = defaultdict(set)
    sources = []
    for build, replay in pairs:
        summary = json.loads((replay / "replay-verification.json").read_text())
        path = replay / "replay-feature-evidence.tsv"
        ledger = build / "feature-ledger.tsv"
        if (summary["build_feature_ledger_sha256"] != digest(ledger)
                or summary["replay_feature_evidence_sha256"] != digest(path)):
            raise ValueError(f"Replay {replay} does not match the build or evidence table")
        with path.open() as source:
            for row in csv.DictReader(source, delimiter="\t"):
                if row["index"] != "0" or row["replay_status"] != "fixed_route_vivado_replay_matched":
                    continue
                _, name = row["feature"].split(".", 1)
                choices[f"{row['tile_type']}.{name}"].add(row["feature"])
        sources.append({"feature_ledger_sha256": digest(ledger),
                        "replay_feature_evidence_sha256": digest(path)})
    return choices, sources


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vivado_inventory", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--build", type=Path, action="append", default=[])
    parser.add_argument("--replay", nargs=2, type=Path, action="append", default=[],
                        metavar=("BUILD", "REPLAY"))
    args = parser.parse_args()
    root = xc7target.database(args.openxc7)
    part = xc7target.PART
    grid = Database(str(root), part).grid()
    by_tile = defaultdict(Counter)
    unmapped_native_properties = defaultdict(Counter)
    sampled_in_builds = defaultdict(Counter)
    builds = {path.resolve(strict=True) for path in args.build}
    builds.update(build.resolve(strict=True) for build, _ in args.replay)
    in_build = build_choices(builds)
    in_replay, replay_evidence = replay_choices(args.replay)
    feature_count = 0
    pattern = re.compile(r"([^/]+)/([^.]+)\.(.+?)(<<->>|<->|->>|->)(.+)")
    seen = set()
    args.output.mkdir()
    with args.vivado_inventory.open() as source, (
        args.output / "routing-choices.tsv"
    ).open("x", newline="") as stream:
        reader = csv.DictReader(source, delimiter="\t")
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        native_columns = [name for name in ("pseudo", "route_through") if name in reader.fieldnames]
        writer.writerow(("tile", "tile_type", "pip", "source_wire", "destination_wire",
                         "candidate_feature", "xray_status", "open_physical_instances",
                         "replayed_physical_instances", *native_columns))
        for row in reader:
            match = pattern.fullmatch(row["pip"])
            if match is None or row["directional"] not in {"0", "1"}:
                raise ValueError(f"Unrecognized Vivado PIP {row}")
            tile, tile_type, src, _, dst = match.groups()
            info = grid.gridinfo_at_tilename(tile)
            if tile != row["tile"] or tile_type != row["tile_type"] or info.tile_type != tile_type:
                raise ValueError(f"Tile metadata differs for {row['pip']}")
            mapper = grid.get_tile_segbits_at_tilename(tile)
            directions = [(src, dst)] if row["directional"] == "1" else [(src, dst), (dst, src)]
            for source_wire, destination in directions:
                key = tile, source_wire, destination
                if key in seen:
                    raise ValueError(f"Duplicate directed PIP choice {key}")
                seen.add(key)
                feature = f"{tile_type}.{destination}.{source_wire}"
                if feature in mapper.ppips:
                    status = f"pseudo_pip_{mapper.ppips[feature].value}"
                else:
                    try:
                        assignments = list(mapper.feature_to_bits(info.bits, feature))
                    except KeyError:
                        status = "no_named_xray_assignment"
                    else:
                        status = "xray_bit_mapping" if assignments else "no_named_xray_assignment"
                by_tile[tile][status] += 1
                feature_count += 1
                observed = len(in_build.get(feature, ()))
                replayed = len(in_replay.get(feature, ()))
                if observed:
                    sampled_in_builds[tile]["choices_observed_in_builds"] += 1
                if replayed:
                    sampled_in_builds[tile]["choices_matched_in_fixed_route_replay"] += 1
                if status == "no_named_xray_assignment":
                    for column in native_columns:
                        if row[column] not in {"", "0", "1"}:
                            raise ValueError(f"Unexpected Vivado {column} on {row['pip']}")
                        value = row[column] or "unavailable"
                        unmapped_native_properties[tile][f"{column}={value}"] += 1
                writer.writerow((tile, tile_type, row["pip"], source_wire, destination, feature,
                                 status, observed, replayed, *(row[name] for name in native_columns)))
    result = {
        "part": part,
        "scope": "Directed Vivado routing choices in the sampled tile instances",
        "directions": feature_count, "tiles": by_tile,
        "sampled_template_choices_with_build_evidence": sampled_in_builds,
        "build_feature_ledgers_sha256": sorted(digest(path / "feature-ledger.tsv") for path in builds),
        "replay_evidence": replay_evidence,
        "prjxray_db": subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD"], text=True).strip(),
        "vivado_pip_inventory_sha256": digest(args.vivado_inventory),
        "meaning_of_no_named_xray_assignment": (
            "The directed PIP name has neither a dedicated segbits entry nor a recorded pseudo-PIP. "
            "Some choices may be implicit, use an alternative feature name, or need a mapping."
        ),
    }
    if native_columns:
        result["unmapped_native_properties"] = unmapped_native_properties
    (args.output / "routing-inventory.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result["tiles"], indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
