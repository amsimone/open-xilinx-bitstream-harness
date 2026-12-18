#!/usr/bin/env python3
"""Audit the actual build's configuration against a fixed-route Vivado replay."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from functools import lru_cache
from pathlib import Path
import re

from verify_lut_sweep import decode_bits
import xc7target


CMT_CLOCK_INPUT = re.compile(
    r"^(HCLK_CMT(?:_L)?_X\d+Y\d+)/HCLK_CMT(?:_L)?\.HCLK_CMT_CK_BUFHCLK\d+->>HCLK_CMT_MUX_PLLE2_CLKIN1$")
# Positions measured with Vivado: the open-only bit that a BUFHCLK0 load on the PLL in that tile sets.
# They are not Project X-Ray lookups, so other parts have none until measured.
CMT_CLOCK_LOADS = {
    ("xc7a35tcpg236-1", "HCLK_CMT_L_X106Y26"): "0040151b_050_25",
    ("xc7a35tcpg236-1", "HCLK_CMT_L_X106Y78"): "0000151b_050_25",
}


def cmt_clock_load(pips, part):
    """The measured PLL-load position for the control's BUFHCLK-to-CLKIN1 switch, or None."""
    tiles = [match.group(1) for pip in pips if (match := CMT_CLOCK_INPUT.match(pip))]
    if len(tiles) != 1:
        raise ValueError("Expected one BUFHCLK-to-PLL CLKIN1 switch in the CMT control")
    if part == "xc7a35tcpg236-1" and not any("HCLK_CMT_CK_BUFHCLK0->>" in pip for pip in pips):
        raise ValueError("The Basys 3 measurements use the BUFHCLK0 source")
    return CMT_CLOCK_LOADS.get((part, tiles[0]))


CMT_BUFHCLK_INPUT = re.compile(
    r"^(HCLK_CMT(?:_L)?_X\d+Y\d+)/HCLK_CMT(?:_L)?\.HCLK_CMT_CK_BUFHCLK(\d+)->>HCLK_CMT_MUX_PLLE2_CLKIN1$")


def loaded_bufhclk_features(pips):
    """The BUFHCLK<n>_USED feature of each HCLK_CMT tile whose BUFHCLK the control routes into a PLL."""
    return {f"{m.group(1)}.HCLK_CMT_CK_BUFHCLK{m.group(2)}_USED" for pip in pips if (m := CMT_BUFHCLK_INPUT.match(pip))}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def coordinate(value):
    frame, word, bit = value.split("_")
    return frame, int(word), int(bit)


def position(value):
    frame, word, bit = value
    return f"{frame}_{word:03d}_{bit:02d}"


def route_counts(report, *, fixed=False):
    labels = ("routable nets", "nets with fixed routing", "fully routed nets",
              "nets with routing errors")
    counts = {}
    for line in report.read_text().splitlines():
        for label in labels:
            if f"# of {label}" in line:
                counts[label] = int(line.split(":")[1])
    if counts["nets with routing errors"] or counts["routable nets"] != counts["fully routed nets"]:
        raise ValueError(f"Incomplete routing in {report}")
    if fixed and counts["routable nets"] != counts["nets with fixed routing"]:
        raise ValueError(f"Some replay routes were not fixed in {report}")
    return counts


def boundary_features(spine):
    with spine.open() as source:
        rows = list(csv.DictReader(source, delimiter="\t"))
    # Older controls traced GCLK0 without recording the index.
    gclks = {row.get("gclk") or "0" for row in rows}
    if len(gclks) != 1:
        raise ValueError("The clock spine table mixes global clock lines")
    gclk, = gclks
    if len(rows) < 2 or any(
        lower["top_node"] != upper["bottom_node"] for lower, upper in zip(rows, rows[1:])
    ):
        raise ValueError(f"Unexpected GCLK{gclk} rebuffer chain")
    if (rows[0]["bottom_node"] in {row["top_node"] for row in rows}
            or rows[-1]["top_node"] in {row["bottom_node"] for row in rows}):
        raise ValueError(f"Expected the GCLK{gclk} chain to end at the outermost rebuffer nodes")
    # The X-Ray fuzzer names the directions in raster order, from high to low
    # site Y. It does not tag segments beyond the last rebuffer at either end.
    return {
        f"{rows[0]['tile']}.GCLK{gclk}_ENABLE_ABOVE",
        f"{rows[-1]['tile']}.GCLK{gclk}_ENABLE_BELOW",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("replay", type=Path)
    parser.add_argument("--clock", type=Path)
    parser.add_argument("--cmt", type=Path, action="append", default=[],
                        help="PLL load control directory, repeat for additional clock regions")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    build, replay = args.build, args.replay
    ledger = build / "feature-ledger.tsv"
    build_info = dict(line.split("\t", 1) for line in (build / "build.tsv").read_text().splitlines())
    part_name = build_info["part"]
    db = xc7target.database(args.openxc7, part_name)
    bitread = args.openxc7 / "bin/bitread"
    part = db / part_name / "part.yaml"

    def read(stream):
        return decode_bits(bitread, part, stream)

    @lru_cache(maxsize=None)
    def pseudo_pips(tile_type):
        path = db / f"ppips_{tile_type.lower()}.db"
        return dict(line.split() for line in path.read_text().splitlines()
                    if line and not line.startswith("#")) if path.is_file() else {}

    replay_routes = route_counts(replay / "route-status.rpt", fixed=True)
    original = read(build / "design.bit")
    rebuilt = read(replay / "replay.bit")
    with_pullup = read(replay / "pudc.bit")
    if args.clock:
        route_counts(args.clock / "route-status.rpt")
        clock_expanded = read(args.clock / "clock-expanded.bit")
    else:
        clock_expanded = set()

    cmt_matched = set()
    terminal = set()
    cmt = set()
    cmt_records = []
    # Per feature, the bits of the PLL-load control that routes that tile's BUFHCLK into its PLL: a measurement
    # on this part, used where the part has no entry in CMT_CLOCK_LOADS.
    loaded = {}
    for control in args.cmt:
        route_counts(control / "route-status.rpt")
        pips = (control / "clock-pips.txt").read_text().splitlines()
        target = cmt_clock_load(pips, part_name)
        clock_bits = read(control / "cmt-clock.bit")
        if target is not None:
            if coordinate(target) not in clock_bits:
                raise ValueError(f"PLL load in {control} did not set {target}")
            cmt_matched.add(coordinate(target))
        cmt.update(clock_bits)
        for feature in loaded_bufhclk_features(pips):
            loaded.setdefault(feature, set()).update(clock_bits)
        terminal.update(boundary_features(control / "clock-spine.tsv"))
        driver = control / "driver.tcl"
        cmt_records.append({
            "position": target,
            "bitstream_sha256": digest(control / "cmt-clock.bit"),
            "driver_sha256": digest(driver if driver.is_file() else Path(__file__).with_name("clock_cmt_probe.tcl")),
            "pips_sha256": digest(control / "clock-pips.txt"),
            "clock_spine_sha256": digest(control / "clock-spine.tsv"),
        })

    original_only = original - rebuilt
    rebuilt_only = rebuilt - original
    pullup_additions = with_pullup - original
    if original - with_pullup:
        raise ValueError("The PUDC_B feature check changed an existing set bit")
    pullup_matched = pullup_additions & rebuilt_only

    counts = Counter()
    assigned = set()
    clock_matched = set()
    boundary = set()
    with ledger.open() as source, (replay / "replay-feature-evidence.tsv").open("w", newline="") as output:
        reader = csv.DictReader(source, delimiter="\t")
        writer = csv.DictWriter(output, fieldnames=[*reader.fieldnames, "replay_status", "differing_coordinates"],
                                delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for row in reader:
            values = {coordinate(key): bool(int(value))
                      for key, value in (assignment.split("=")
                                         for assignment in row["frame_bits"].split(";") if assignment)}
            assigned.update(values)
            mismatches = {coord: value for coord, value in values.items() if (coord in rebuilt) != value}
            if not values:
                _, name = row["feature"].split(".", 1)
                kind = pseudo_pips(row["tile_type"]).get(f"{row['tile_type']}.{name}")
                status = f"documented_no_direct_bits_{kind}" if kind else "unresolved_no_direct_bits"
            elif any((coord in original) != value for coord, value in values.items()):
                status = "ledger_disagrees_with_open_bitstream"
            elif not mismatches:
                status = "fixed_route_vivado_replay_matched"
            elif row["tile_type"] == "CLK_BUFG_REBUF" and all(
                value and coord in clock_expanded for coord, value in mismatches.items()
            ):
                status = "clock_load_extension_matched"
                clock_matched.update(mismatches)
            elif all(value and coord in cmt_matched for coord, value in mismatches.items()):
                status = "clock_cmt_probe_matched"
            elif row["feature"] in loaded and all(
                value and coord in loaded[row["feature"]] for coord, value in mismatches.items()
            ):
                status = "clock_cmt_probe_matched"
                cmt_matched.update(mismatches)
            elif row["feature"] in terminal and args.clock and all(
                value and coord not in clock_expanded and coord not in cmt
                for coord, value in mismatches.items()
            ):
                status = "open_policy_sets_clock_spine_terminal"
                boundary.update(mismatches)
            else:
                status = "replay_difference_open"
            counts[status] += 1
            writer.writerow({**row, "replay_status": status,
                             "differing_coordinates": ",".join(sorted(map(position, mismatches)))})

    cmt_matched &= original_only
    unresolved_open = original_only - clock_matched - cmt_matched - boundary
    unresolved_replay = rebuilt_only - pullup_matched
    board = "Basys 3" if part_name == xc7target.DEFAULT_PART else part_name
    report = {
        "scope": f"Routed {board} build, FASM replay and controlled default/clock comparisons",
        "build_top": build_info["top"],
        "build_seed": int(build_info["seed"]),
        "build_feature_ledger_sha256": digest(ledger),
        "replay_feature_evidence_sha256": digest(replay / "replay-feature-evidence.tsv"),
        "open_bitstream_sha256": digest(build / "design.bit"),
        "vivado_replay_bitstream_sha256": digest(replay / "replay.bit"),
        "vivado_route_status_sha256": digest(replay / "route-status.rpt"),
        "vivado_replay_routes": replay_routes,
        "replay_netlist_sha256": digest(replay / "replay.v"),
        "replay_constraints_sha256": digest(replay / "replay.tcl"),
        "fasm2bels_local_patch_sha256": digest(replay / "fasm2bels-local.patch"),
        "pudc_control_fasm_sha256": digest(replay / "pudc.fasm"),
        "frame_decoder_part_yaml_sha256": digest(part),
        "feature_instances_by_evidence": dict(sorted(counts.items())),
        "assigned_positions": len(assigned),
        "open_set_positions": len(original),
        "reference_set_positions": len(rebuilt),
        "replay_only_positions_explained_by_pudc_b_pullup": sorted(map(position, pullup_matched)),
        "open_only_positions_seen_with_expanded_clock_load": sorted(map(position, clock_matched)),
        "open_only_positions_seen_with_pll_load": sorted(map(position, cmt_matched)),
        "open_only_clock_spine_terminal_positions": sorted(map(position, boundary)),
        "unresolved_open_only_positions": sorted(map(position, unresolved_open)),
        "unresolved_replay_only_positions": sorted(map(position, unresolved_replay)),
        "pudc_control_only_positions": sorted(map(position, pullup_additions - pullup_matched)),
        "hardware": "pending",
    }
    if args.clock:
        report["vivado_expanded_clock_bitstream_sha256"] = digest(args.clock / "clock-expanded.bit")
        report["vivado_expanded_clock_driver_sha256"] = digest(Path(__file__).with_name("clock_rebuffer_probe.tcl"))
    if cmt_records:
        base = cmt_records[0]
        report["vivado_cmt_clock_bitstream_sha256"] = base["bitstream_sha256"]
        report["vivado_cmt_clock_driver_sha256"] = base["driver_sha256"]
        report["vivado_cmt_clock_pips_sha256"] = base["pips_sha256"]
        report["vivado_clock_spine_sha256"] = base["clock_spine_sha256"]
        if len(cmt_records) > 1:
            report["vivado_cmt_clock_transfers"] = cmt_records[1:]
    (replay / "replay-verification.json").write_text(json.dumps(report, indent=2) + "\n")
    print(dict(counts))
    print(f"Unexplained frame positions: {len(unresolved_open)} open-only, {len(unresolved_replay)} Vivado-only")


if __name__ == "__main__":
    main()
