#!/usr/bin/env python3
"""Verify the complete two-clock PHASER channel matrix and individual roles."""

import argparse
import csv
from functools import partial
import json
from pathlib import Path

from compare_fasm_replay import coordinate, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


def profiles(directory, base, read, expected, region):
    with (directory / "profiles.tsv").open() as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    manifest = "".join(f"{row['case']}\t{row['frequency']}\t{row['memory']}\n" for row in rows)
    if manifest != (directory / "controls.tsv").read_text():
        raise ValueError(f"The requested PHASER channel pairs differ from {directory}")
    result = {}
    for row in rows:
        name = row["case"]
        frequency, memory = int(row["frequency"]), int(row["memory"])
        state = f"f{frequency}m{memory}"
        if state in result or frequency == memory:
            raise ValueError(f"Conflicting PHASER rebuffer routes in {directory}")
        bitstream = directory / f"{name}.bit"
        actual = to_absolute(changes(base, read(bitstream)))
        if state in expected and actual != expected[state]:
            raise ValueError(f"The native {region} {state} route differs from the sealed full-frame prediction")
        route = route_counts(directory / f"{name}-route.rpt")
        if (route["nets with routing errors"] or route["fully routed nets"] != route["routable nets"]
                or route.get("nets with fixed routing", 0) != 2):
            raise ValueError(f"The composed PHASER routes are incomplete in {directory}/{name}")
        pips = {}
        for group, original, channel in (("frequency_ref", 0, frequency), ("memory_ref", 3, memory)):
            old, new = (set((directory / f"{name}-{group}-{status}.txt").read_text().splitlines())
                        for status in ("before", "after"))
            expected_count = 0 if channel == original else 4
            if len(old - new) != expected_count or len(new - old) != expected_count:
                raise ValueError(f"Unexpected {group} PIP changes in {directory}/{name}")
            pips[group] = {"removed": sorted(old - new), "added": sorted(new - old)}
        result[state] = {"bitstream_sha256": digest(bitstream), "complete_signed_delta": actual,
                         "route_counts": route, "pips": pips}
    if not expected.keys() <= result.keys():
        raise ValueError(f"Native {region} experiment is missing planned profiles")
    return result


def absolute_clock_profiles(sites, baselines, matrix):
    channel_pairs = [(f"f{frequency}m{memory}", frequency, memory)
                     for frequency in range(4) for memory in range(4) if frequency != memory]
    signatures = {}
    for channel in range(4):
        signatures[tuple(channel in (f, m) for _, f, m in channel_pairs)] = "occupied", channel
        signatures[tuple(channel == m for _, _, m in channel_pairs)] = "memory_selector", channel
    for weight in (1, 2):
        signatures[tuple(bool(f & weight) for _, f, _ in channel_pairs)] = "frequency_index_bit", weight
        signatures[tuple(bool(m & weight) for _, _, m in channel_pairs)] = "memory_index_bit", weight

    regions = {}
    frame_positions = set()
    for region, addend in (("lower", 0x400000), ("upper", 0)):
        records = sites[region]
        coordinates = sorted({coordinate(key) for case in records.values() for key in case["complete_signed_delta"]})
        frame_positions.update(coordinates)
        groups = {}
        for address, word, bit in coordinates:
            coord = address, word, bit
            key = f"{address}_{word:03d}_{bit:02d}"
            pattern = tuple(bool(records[name]["complete_signed_delta"].get(key, coord in baselines[region]))
                            for name, _, _ in channel_pairs)
            if pattern not in signatures:
                raise ValueError(f"The measured PHASER clock behavior at {key} has no supported expression")
            role, factor = signatures[pattern]
            relative = f"{int(address, 16) - addend:08x}_{word:03d}_{bit:02d}"
            groups.setdefault(role, {}).setdefault(str(factor), []).append(relative)
        regions[region] = groups
    if regions["upper"] != regions["lower"] or len(frame_positions) != 80:
        raise ValueError("The absolute PHASER clock profiles did not transfer across both regions")
    return {**TOOL, "status": "controlled-phaser-reference-clock-absolute-profiles-verified",
            "scope": "Both reference clocks active on distinct channels with fixed MMCM and PHASER endpoints",
            "positions_normalized_to": "upper clock region",
            "normalized_role_positions": regions["upper"], "controlled_frame_masks": compact_masks(frame_positions),
            "channel_matrix_sha256": digest(matrix)}


def main():
    parser = argparse.ArgumentParser()
    for name in ("combined", "matrix", "single", "lower_reference", "upper_reference"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--clock-profiles", type=Path,
                        help="write the absolute channel encoding shared by the two clock regions")
    args = parser.parse_args()
    combined_path = args.combined / "predictions.json"
    matrix_path = args.matrix / "predictions.json"
    combined = json.loads(combined_path.read_text())
    matrix = json.loads(matrix_path.read_text())
    single = json.loads(args.single.read_text())
    if (matrix["single_switch_record_sha256"] != digest(args.single)
            or combined["single_transition_evidence_sha256"] != digest(args.single)
            or matrix["lower_combination_plan_sha256"] != digest(combined_path)):
        raise ValueError("The composed PHASER matrix uses different calibration inputs")
    read = partial(read_stream, args.openxc7, xc7target.database(args.openxc7) / PART / "part.yaml")
    single_cases = {"f0m3": "round-01", "f1m3": "round-02", "f2m3": "round-03",
                    "f0m1": "round-05", "f0m2": "round-06"}
    sequence = {"frequency1_memory2": "f1m2", "frequency2_memory1": "f2m1"}
    result = {}
    data = {}
    for region, reference in (("lower", args.lower_reference), ("upper", args.upper_reference)):
        base = read(reference / "reference.bit")
        data[region] = base
        if digest(reference / "reference.dcp") != single[f"{region}_checkpoint_sha256"]:
            raise ValueError(f"The {region} PHASER checkpoint hash changed")
        predicted = {sequence[case]: delta for case, delta in combined["predicted_deltas"][region].items()}
        first = profiles(args.combined / region, base, read, predicted, region)
        tail = profiles(args.matrix / region, base, read, matrix["independent_checks"][region], region)
        result[region] = {state: single[region][case] for state, case in single_cases.items()} | first | tail
        if len(result[region]) != 12:
            raise ValueError(f"The {region} PHASER matrix lacks legal channel pairs")
        if region == "lower" and matrix["lower_truth_table"] != {
                state: item["complete_signed_delta"] for state, item in result[region].items()}:
            raise ValueError("The verified lower truth table changed")

    roles = {}
    relative = {"channel_1_occupied": (0x1c, 33, 3), "memory_reference_channel_1": (0x1d, 33, 28)}
    for region, first in (("lower", 0x401500), ("upper", 0x1500)):
        roles[region] = {}
        for name, (minor, word, bit) in relative.items():
            key = f"{first + minor:08x}_{word:03d}_{bit:02d}"
            initial = int(coordinate(key) in data[region])
            roles[region][name] = key
            for state, entry in result[region].items():
                observed = entry["complete_signed_delta"].get(key, initial)
                expected = int(state[3] == "1" or (name == "channel_1_occupied" and state[1] == "1"))
                if observed != expected:
                    raise ValueError(f"Candidate role {name} failed in {region} {state}")
    masks = compact_masks(coordinate(key) for roles_in_region in roles.values() for key in roles_in_region.values())
    record = {**TOOL, "status": "controlled-phaser-reference-clock-channel-roles-verified", "sites": result,
              "scope": "Distinct frequency and memory reference channels with two fixed endpoints and clock sources",
              "roles": roles, "controlled_frame_masks": masks,
              "single_transition_sha256": digest(args.single), "combined_predictions_sha256": digest(combined_path),
              "matrix_predictions_sha256": digest(matrix_path)}
    if args.clock_profiles:
        with args.clock_profiles.open("x") as output:
            output.write(json_text(absolute_clock_profiles(result, data, matrix_path)))
    print(json_text(record), end="")


if __name__ == "__main__":
    main()
