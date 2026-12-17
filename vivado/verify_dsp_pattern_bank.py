#!/usr/bin/env python3
"""Verify exact frame changes and extract or transfer DSP pattern controls."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re

from prjxray.db import Database

from compare_fasm_replay import position, route_counts
from dsp_pattern_bank import cases, cases_text, coded_sites, coordinates, inventory, predicted, transfer_sites
from lut_bank import PART, digest
from verify_dsp_pattern_reference import FIELDS, WIDTH
from verify_lut_bank import relative_text
from verify_lut_sweep import decode_bits
from verify_ram_reference import compact_masks
import xc7target


def extract(database, sites, baseline, planes, count):
    codes = defaultdict(int)
    for plane, coords in enumerate(planes):
        for coord in coords:
            codes[coord] |= 1 << plane
    if len(codes) != count or set(codes.values()) != set(range(1, count + 1)):
        raise ValueError("Every DSP data bit must produce a unique nonzero code")
    if not baseline.isdisjoint(codes):
        raise ValueError("Unexpected cleared bits during DSP pattern extraction")
    by_site = defaultdict(dict)
    ordered = list(sites)
    for (frame, word, bit), code in codes.items():
        site_index, local_bit = divmod(code - 1, len(FIELDS) * WIDTH)
        field_index, index = divmod(local_bit, WIDTH)
        site = ordered[site_index]
        _, _, layout = sites[site]
        by_site[site][f"{FIELDS[field_index]}[{index}]"] = relative_text(
            (int(frame, 16) - layout.base_address, word - layout.offset, bit, 1)
        )

    templates = {}
    for site, roles in by_site.items():
        kind = sites[site][1]
        if templates.setdefault(kind, roles) != roles:
            raise ValueError(f"Recovered DSP assignments disagree for {kind}")
    absolute = coordinates(sites, templates)
    grid = database.grid()
    gaps = []
    for site, fields in absolute.items():
        tile, kind, layout = sites[site]
        tile_type, half = kind.split(".")
        geometry = grid.gridinfo_at_tilename(tile).bits
        mapper = grid.get_tile_segbits_at_tilename(tile)
        for field, coord in fields.items():
            name, index = field[:-1].split("[")
            feature = f"{tile_type}.DSP48.DSP_{half}.{name}"
            try:
                records = [bit for _, bit in mapper.feature_to_bits(geometry, feature, int(index))]
            except KeyError:
                records = []
            expected = [(f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32, bit.isset)
                        for bit in records]
            if expected != [(*coord, True)]:
                gaps.append({"site": site, "feature": field, "observed": position(coord)})
    return templates, absolute, gaps


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    run = args.run
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    database = Database(str(root), PART)
    available = inventory(args.inventory, database)
    transfer = args.model is not None
    record = json.loads((run / "experiment.json").read_text())
    sites = transfer_sites(available, record["batch"]) if transfer else coded_sites(available)
    vectors = cases(sites, transfer)
    driver = Path(__file__).with_name("dsp_pattern_bank_sweep.tcl")
    if (record["sites"] != list(sites) or record["part"] != PART
            or record["inventory_sha256"] != digest(args.inventory)
            or record["driver_sha256"] != digest(driver)
            or record["frame_decoder_part_yaml_sha256"] != digest(part)
            or record["mode"] != ("transfer" if transfer else "extract")):
        raise ValueError("The DSP bank experiment inputs changed")
    for name, sha256 in record["files_sha256"].items():
        if digest(run / name) != sha256:
            raise ValueError(f"Recorded DSP experiment file changed {name}")
    settings = run / "settings.tsv"
    if settings.read_text() != cases_text(vectors):
        raise ValueError("Vivado did not apply the complete DSP test matrix")

    if transfer:
        if record["model_sha256"] != digest(args.model):
            raise ValueError("The DSP transfer model changed")
        model = json.loads(args.model.read_text())
        roles = coordinates(sites, model["templates"])
        predictions = {case: predicted(roles, values) for case, values in vectors.items()}
        saved = json.loads((run / "predicted.json").read_text())
        if saved != {case: sorted(map(position, coords)) for case, coords in predictions.items()}:
            raise ValueError("Cannot reproduce the recorded transfer predictions")

    bitread = args.openxc7 / "bin/bitread"
    streams = {case: run / f"{case}.bit" for case in vectors}
    baseline = decode_bits(bitread, part, streams["zero"])
    differences = {}
    for case, stream in streams.items():
        if case not in ("zero", "held_out"):
            differences[case] = baseline ^ decode_bits(bitread, part, stream)
    if not transfer:
        templates, roles, gaps = extract(database, sites, baseline, differences.values(), record["positions"])
        record.update(templates=templates, project_xray_differences=gaps)
        predictions = {case: predicted(roles, values) for case, values in vectors.items()}
    positions = {coord for fields in roles.values() for coord in fields.values()}
    if len(positions) != record["positions"] or not positions.isdisjoint(baseline):
        raise ValueError("The baseline or decoded scope disagrees with the DSP model")
    differences["held_out"] = baseline ^ decode_bits(bitread, part, streams["held_out"])
    for case, changes in differences.items():
        residual = changes ^ predictions[case]
        if residual:
            raise ValueError(f"{case} differs at {len(residual)} positions, including {position(min(residual))}")
        print(f"{case} matched all decoded frame data")
    log = (run / "console.log").read_text()
    elapsed = re.findall(r"^write_bitstream: Time \(s\): cpu = [\d:]+ ; elapsed = ([\d:]+)", log, re.M)
    route_report = run / "route-status.rpt"
    record.update(
        status="controlled-dsp-bank-transferred" if transfer else "controlled-dsp-bank-extracted",
        scope="Per-bit DSP48E1 MASK and PATTERN with fixed PATDET mode and physical routes",
        vivado="2026.2", vivado_build="6713330",
        controlled_frame_masks=compact_masks(positions),
        held_out_result="exact-decoded-frame-data-match",
        bitstreams_sha256={case: digest(stream) for case, stream in streams.items()},
        vivado_bitstream_elapsed=elapsed, checkpoint_sha256=digest(run / "bank.dcp"),
        settings_sha256=digest(settings), route_counts=route_counts(route_report),
    )
    (run / "dsp-bank-verification.json").write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")
    print(f"Verified {len(positions)} DSP pattern positions at {len(sites)} sites")


if __name__ == "__main__":
    main()
