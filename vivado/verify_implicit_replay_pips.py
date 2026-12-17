#!/usr/bin/env python3
"""Check implicit route choices on a native checkpoint with verified replay frames."""

import argparse
import csv
import json
from pathlib import Path
import re

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
import xc7target


TERMINAL = re.compile(r"(INT_[LR]_X\d+Y\d+)/(INT_[LR])\.((?:FAN|BYP)_ALT[0-7])->>((?:FAN|BYP)(?:_L)?[0-7])")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("native", type=Path)
    parser.add_argument("label")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    database = xc7target.database(args.openxc7)
    part = database / PART / "part.yaml"
    reference = args.replay / "replay.bit"
    manifest = args.replay / "replay-verification.json"
    evidence = args.replay / "replay-feature-evidence.tsv"
    replay = json.loads(manifest.read_text())
    if (replay["vivado_replay_bitstream_sha256"] != digest(reference)
            or replay["replay_feature_evidence_sha256"] != digest(evidence)
            or replay["frame_decoder_part_yaml_sha256"] != digest(part)
            or replay["unresolved_open_only_positions"] or replay["unresolved_replay_only_positions"]):
        raise ValueError("Expected an intact fixed-route replay with no unexplained frame changes")
    active = args.native / f"{args.label}-active-pips.txt"
    bitstream = args.native / f"{args.label}-replay.bit"
    report = args.native / f"{args.label}-route-status.rpt"
    counts = route_counts(report, fixed=True)
    if counts != replay["vivado_replay_routes"]:
        raise ValueError("The native checkpoint routing counts differ from the verified replay")
    if read_stream(args.openxc7, part, bitstream) != read_stream(args.openxc7, part, reference):
        raise ValueError("The checkpoint with physical PIP evidence changed the decoded frames")
    db = Database(database, PART)
    grid = db.grid()
    with evidence.open() as stream:
        documented = {row["feature"] for row in csv.DictReader(stream, delimiter="\t")
                      if row["replay_status"] == "documented_no_direct_bits_always"}
    selected = set()
    for pip in active.read_text().splitlines():
        match = TERMINAL.fullmatch(pip)
        if match is None:
            raise ValueError(f"Unexpected native terminal switch {pip}")
        tile, kind, source, destination = match.groups()
        if f"{tile}.{destination}.{source}" not in documented:
            continue
        feature = f"{kind}.{destination}.{source}"
        mapper = db.get_tile_segbits(kind)
        if (grid.gridinfo_at_tilename(tile).tile_type != kind or feature not in mapper.ppips
                or feature in mapper.segbits.get(BlockType.CLB_IO_CLK, {})):
            raise ValueError(f"Unexpected configuration assignment for {pip}")
        selected.add((tile, feature))
    if not selected:
        raise ValueError("No implicit terminal switch matched the routed feature ledger and Vivado")
    result = {**TOOL, "status": "controlled-routing-implicit-verified", "verification": "exact-decoded-frame-data-match",
              "scope": "Implicit FAN and BYP terminal PIPs in a verified fixed-route replay",
              "controlled_frame_masks": [], "positions": 0,
              "implicit_mux_choices": [{"tile": tile, "feature": feature} for tile, feature in sorted(selected)],
              "native_pips_sha256": digest(active), "native_bitstream_sha256": digest(bitstream),
              "replay_verification_sha256": digest(manifest), "replay_evidence_sha256": digest(evidence),
              "driver_sha256": digest(Path(__file__)), "part_yaml_sha256": digest(part), "route_counts": counts}
    print(json_text(result), end="")


if __name__ == "__main__":
    main()
