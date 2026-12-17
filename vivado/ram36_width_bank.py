#!/usr/bin/env python3
"""Measure and transfer the four RAMB36E1 true-dual-port width fields."""

import argparse
import csv
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import position, route_counts
from lut_bank import digest, PART
from ram36_output_bank import selected_sites, site_inventory, source_text
from slicem_wide_ram import json_text, read_stream, TOOL
from transfer_io_differential_slots import relative
from verify_io_differential_slots import changes, relative_fields, shared_fields, to_absolute, to_relative, translated
from verify_ram_reference import compact_masks
import xc7target


FIELDS = ("READ_WIDTH_A", "WRITE_WIDTH_A", "READ_WIDTH_B", "WRITE_WIDTH_B")
WIDTHS = (1, 2, 4, 9, 18, 36)
BASE = (36,) * len(FIELDS)


def write_matrix(path, cases):
    with path.open("x", newline="") as stream:
        rows = csv.writer(stream, delimiter="\t", lineterminator="\n")
        rows.writerow(("case", "site", *FIELDS))
        for case, settings in cases.items():
            rows.writerows((case, site, *widths) for site, widths in settings.items())


def verify_matrix(path, expected):
    actual = {}
    with path.open() as stream:
        rows = csv.DictReader(stream, delimiter="\t")
        if rows.fieldnames != ["case", "site", *FIELDS]:
            raise ValueError(f"Unexpected RAM width matrix columns in {path}")
        for row in rows:
            settings = actual.setdefault(row["case"], {})
            if row["site"] in settings:
                raise ValueError(f"Duplicate RAM site in a case in {path}")
            settings[row["site"]] = tuple(int(row[field]) for field in FIELDS)
    if actual != expected:
        raise ValueError(f"Unexpected RAM width cases in {path}")


def matrices(sites, batch):
    uniform = {"width_36": dict.fromkeys(sites, BASE)}
    if not batch:
        for index, field in enumerate(FIELDS):
            for width in WIDTHS[:-1]:
                uniform[f"{field.lower()}_{width}"] = dict.fromkeys(sites, (*BASE[:index], width, *BASE[index + 1:]))
    mixes = {}
    for case in range(len(WIDTHS) if batch else 4):
        mixes[f"width_mix_{case + 1}"] = {
            site: tuple(WIDTHS[(case + index * 2 + site_index * 3) % len(WIDTHS)] for index in range(len(FIELDS)))
            for site_index, site in enumerate(sites)
        }
    return uniform, mixes


def extract(sites, controls, read, baseline):
    templates = {kind: {} for kind, _ in sites.values()}
    windows = [window for _, window in sites.values()]
    for case in controls:
        if case == "width_36":
            continue
        fields = changes(baseline, read(case))
        if not fields or shared_fields(fields, windows):
            raise ValueError(f"Unexpected RAM width changes in {case}")
        for kind, window in sites.values():
            template = relative_fields(fields, window)
            if not template or templates[kind].setdefault(case, template) != template:
                raise ValueError(f"Inconsistent {kind} width encoding in {case}")
    return templates


def predict(sites, templates, mixes):
    predictions = {}
    for case, settings in mixes.items():
        expected = {}
        for site, widths in settings.items():
            kind, window = sites[site]
            for field, width in zip(FIELDS, widths):
                if width == 36:
                    continue
                assignments = translated(templates[kind][f"{field.lower()}_{width}"], window)
                if expected.keys() & assignments.keys():
                    raise ValueError(f"RAM width fields overlap at {site} in {case}")
                expected.update(assignments)
        predictions[case] = expected
    return predictions


def verify_xray(database, sites, cases, image):
    checks = 0
    for site, widths in cases.items():
        kind, window = sites[site]
        mapper = database.get_tile_segbits(kind)
        for field, width in zip(FIELDS, widths):
            odd = f"RAMB36.BRAM36_{field}_1"
            half_width = max(width // 2, 1)
            features = ((odd, width in (1, 9)), (f"RAMB18_Y0.{field}_{half_width}", True),
                        (f"RAMB18_Y1.{field}_{half_width}", True))
            for feature, enabled in features:
                mapped = mapper.feature_to_bits({BlockType.CLB_IO_CLK: window}, f"{kind}.{feature}")
                for _, bit in mapped:
                    coord = f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32
                    if (coord in image) != (enabled and bit.isset):
                        raise ValueError(f"Project X-Ray width assignment differs for {site}.{feature} at {position(coord)}")
            checks += 1
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "prepare-open", "predict", "verify"))
    parser.add_argument("inventory", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--batch", type=int, choices=(1, 2))
    parser.add_argument("--model", type=Path)
    parser.add_argument("--case", help="A held-out width mixture for prepare-open")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if bool(args.model) != bool(args.batch):
        parser.error("A transfer requires a pilot model and a batch number")
    db = xc7target.database(args.openxc7)
    part = db / PART / "part.yaml"
    database = Database(str(db), PART)
    sites = selected_sites(site_inventory(args.inventory, database), args.batch)
    uniform, mixes = matrices(sites, args.batch)
    run = args.run
    if args.phase == "prepare-open":
        if args.case not in mixes:
            parser.error("prepare-open requires a held-out width mixture selected with --case")
        run.mkdir()
        (run / "bank.v").write_text(source_text(sites, shared_narrow_inputs=True, widths=mixes[args.case]))
        pins = Path(__file__).with_name("basys3.xdc").read_text()
        placement = "".join(f"set_property BEL {site}/RAMB36E1 [get_cells ram_{index}]\n"
                            for index, site in enumerate(sites))
        (run / "pins.xdc").write_text(pins + placement)
        return
    if args.phase == "prepare":
        run.mkdir()
        (run / "bank.v").write_text(source_text(sites, shared_narrow_inputs=True))
        write_matrix(run / "widths.tsv", uniform)
        write_matrix(run / "heldouts.tsv", mixes)
        return
    verify_matrix(run / "widths.tsv", uniform)
    verify_matrix(run / "heldouts.tsv", mixes)
    verify_matrix(run / "settings.tsv", uniform)

    def read(case):
        return read_stream(args.openxc7, part, run / f"{case}.bit")

    baseline = read("width_36")
    recorded = {}
    if args.model:
        model = json.loads(args.model.read_text())
        if (model["part"] != PART or model["part_yaml_sha256"] != digest(part)
                or model["status"] != "controlled-ram36-width-extracted"):
            raise ValueError("Expected the verified Basys 3 RAM width pilot record")
        templates = {kind: {case: relative(fields) for case, fields in rows.items()}
                     for kind, rows in model["relative_assignments"].items()}
        recorded["model_sha256"] = digest(args.model)
    else:
        templates = extract(sites, uniform, read, baseline)

    predicted = predict(sites, templates, mixes)
    plan = {**TOOL, **recorded, "part_yaml_sha256": digest(part), "batch": args.batch,
            "scope": "Four width fields in fixed-placement true-dual-port RAMB36E1",
            "site_inventory_sha256": digest(args.inventory), "checkpoint_sha256": digest(run / "reference.dcp"),
            "baseline_sha256": digest(run / "width_36.bit"), "route_counts": route_counts(run / "route-status.rpt"),
            "rtl_sha256": digest(run / "bank.v"),
            "heldout_matrix_sha256": digest(run / "heldouts.tsv"), "controls_matrix_sha256": digest(run / "widths.tsv"),
            "driver_sha256": digest(Path(__file__).with_name("sweep_hardblock_attributes.tcl")),
            "relative_assignments": {kind: {case: to_relative(fields) for case, fields in rows.items()}
                                     for kind, rows in templates.items()},
            "sites": list(sites), "cases": {case: to_absolute(fields) for case, fields in predicted.items()}}
    manifest = run / "ram36-width-predictions.json"
    if args.phase == "predict":
        with manifest.open("x") as output:
            output.write(json_text(plan))
        return
    if plan != json.loads(manifest.read_text()):
        raise ValueError("Saved RAM width predictions changed")
    effective = run / "heldout" / "settings.tsv"
    verify_matrix(effective, mixes)

    checked = set()
    sources = {}
    xray_checks = 0
    for case, settings in (uniform | mixes).items():
        image = read(case)
        xray_checks += verify_xray(database, sites, settings, image)
        delta = changes(baseline, image)
        if case in predicted and delta != predicted[case]:
            raise ValueError(f"Complete frame data differs for RAM width mixture {case}")
        checked.update(delta)
        sources[case] = digest(run / f"{case}.bit")
    status = "controlled-ram36-width-transferred" if args.batch else "controlled-ram36-width-extracted"
    record = {**plan, "status": status, "prediction_sha256": digest(manifest), "bitstreams_sha256": sources,
              "effective_controls_sha256": digest(run / "settings.tsv"), "effective_heldouts_sha256": digest(effective),
              "project_xray_width_field_instances": xray_checks,
              "positions": len(checked), "controlled_frame_masks": compact_masks(checked)}
    (run / "ram36-width-verification.json").write_text(json_text(record))
    print(f"Verified {len(predicted)} complete frame images and {len(checked)} RAM width positions")


if __name__ == "__main__":
    main()
