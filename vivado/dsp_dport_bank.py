#!/usr/bin/env python3
"""Prepare and verify DSP48E1 D-port and preadder register frame settings."""

import argparse
import json
from pathlib import Path
from random import Random

from prjxray.db import Database

from compare_fasm_replay import position, route_counts
from dsp_pattern_bank import coded_sites, inventory, source_text, transfer_sites
from lut_bank import PART, digest
from verify_lut_bank import relative_coordinate, relative_text
from verify_lut_sweep import decode_bits
from verify_ram_reference import compact_masks
import xc7target


PROPERTIES = ("USE_DPORT", "ADREG", "DREG")
MODES = (("TRUE", 0, 0), ("TRUE", 1, 0), ("TRUE", 0, 1), ("TRUE", 1, 1), ("FALSE", 0, 0), ("FALSE", 1, 1))
CONTROLS = {"adreg": 1, "dreg": 2, "dport_off": 4}


def make_cases(sites, transfer):
    controls = {"zero": 0, "both": 3, "dport_off": 4, "off_requested_regs": 5}
    if not transfer:
        controls.update(adreg=1, dreg=2)
    cases = {case: dict.fromkeys(sites, index) for case, index in controls.items()}
    random = Random(5409)
    cases["held_out"] = {site: random.randrange(len(MODES)) for site in sites}
    return cases


def settings_text(cases):
    return "\t".join(("case", "site", *PROPERTIES)) + "\n" + "".join(
        "\t".join((case, site, *map(str, MODES[index]))) + "\n"
        for case, rows in cases.items() for site, index in rows.items()
    )


def extract(sites, data):
    windows = {}
    templates = {}
    for _, kind, layout in sites.values():
        templates[kind] = {name: [] for name in CONTROLS}
        first_word = int(kind[-1]) * 5
        for minor in range(layout.frames):
            for word in range(first_word, first_word + 5):
                physical = f"{layout.base_address + minor:08x}", layout.offset + word
                if physical in windows:
                    raise ValueError(f"DSP extraction windows overlap at {physical}")
                windows[physical] = kind, minor, word
    baseline = data["zero"]
    for name in CONTROLS:
        for coord in sorted(baseline ^ data[name]):
            if coord[:2] not in windows:
                raise ValueError(f"The {name} change extended beyond its DSP window at {position(coord)}")
            kind, minor, word = windows[coord[:2]]
            templates[kind][name].append(relative_text((minor, word, coord[2], int(coord not in baseline))))
    return templates


def translate(sites, templates):
    roles = {}
    for site, (_, kind, layout) in sites.items():
        first_word = int(kind[-1]) * 5
        controls = templates[kind]
        if controls.keys() != CONTROLS.keys() or any(not row for row in controls.values()):
            raise ValueError(f"Incomplete D-port evidence for {kind}")
        for name, changes in controls.items():
            decoded = {}
            for entry in changes:
                minor, word, bit, value = relative_coordinate(entry)
                if not (0 <= minor < layout.frames and first_word <= word < first_word + 5
                        and word < layout.words and 0 <= bit < 32 and value in (0, 1)):
                    raise ValueError(f"Invalid D-port mapping for {kind}/{name}")
                coord = f"{layout.base_address + minor:08x}", layout.offset + word, bit
                if coord in decoded:
                    raise ValueError(f"Repeated DSP control position at {position(coord)}")
                decoded[coord] = value
            roles[site, name] = decoded
    return roles


def predict(cases, roles):
    expected = {}
    for case, rows in cases.items():
        changed = {}
        for site, index in rows.items():
            enabled, adreg, dreg = MODES[index]
            applied = (("dport_off",) if enabled == "FALSE" else
                       tuple(name for name, flag in (("adreg", adreg), ("dreg", dreg)) if flag))
            for name in applied:
                for coord, value in roles[site, name].items():
                    if coord in changed:
                        raise ValueError(f"D-port controls overlap in {case} at {position(coord)}")
                    changed[coord] = value
        expected[case] = changed
    return expected


def prediction_text(predictions):
    result = {case: {position(coord): value for coord, value in entries.items()}
              for case, entries in predictions.items()}
    return json.dumps(result, sort_keys=True, indent=2) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "verify"))
    parser.add_argument("inventory", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--batch", type=int, choices=(1, 2))
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if bool(args.model) != bool(args.batch):
        parser.error("Transfer requires a pilot record and one of its two batches")
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    run = args.run
    available = inventory(args.inventory, Database(str(root), PART))
    sites = transfer_sites(available, args.batch) if args.model else coded_sites(available)
    cases = make_cases(sites, bool(args.model))
    files = {"bank.v": source_text(sites, use_dport=True), "cases.tsv": settings_text(cases)}
    record = {
        "part": PART, "vivado": "2026.2", "vivado_build": "6713330", "sites": list(sites),
        "batch": args.batch, "inventory_sha256": digest(args.inventory), "part_yaml_sha256": digest(part),
        "driver_sha256": digest(Path(__file__).with_name("sweep_hardblock_attributes.tcl")),
    }
    if args.model:
        model = json.loads(args.model.read_text())
        if model["part"] != PART or model["status"] != "controlled-dsp-dport-extracted":
            raise ValueError("Expected a verified D-port calibration model")
        templates = model["templates"]
        files["predictions.json"] = prediction_text(predict(cases, translate(sites, templates)))
        record["model_sha256"] = digest(args.model)
    files["experiment.json"] = json.dumps(record, sort_keys=True, indent=2) + "\n"
    if args.phase == "prepare":
        run.mkdir()
        for name, contents in files.items():
            (run / name).write_text(contents)
        print(f"Prepared {len(cases)} D-port cases at {len(sites)} DSP sites")
        return
    if (any((run / name).read_text() != contents for name, contents in files.items()) or
            (run / "settings.tsv").read_text() != files["cases.tsv"]):
        raise ValueError("The D-port fixture, saved predictions, or applied settings changed")
    streams = {case: run / f"{case}.bit" for case in cases}
    data = {case: decode_bits(args.openxc7 / "bin/bitread", part, stream) for case, stream in streams.items()}
    if not args.model:
        templates = extract(sites, data)
        record["templates"] = templates
    roles = translate(sites, templates)
    expected = predict(cases, roles)
    baseline = data["zero"]
    if decode_bits(args.openxc7 / "bin/bitread", part, run / "reference.bit") != baseline:
        raise ValueError("The explicit zero case changed the reference frame image")
    for case, delta in expected.items():
        if (baseline ^ data[case]) != delta.keys() or any((coord in baseline) == bool(value) for coord, value in delta.items()):
            raise ValueError(f"The complete D-port frame image differs in {case}")
    varied = set().union(*(set(changes) for changes in expected.values()))
    if len(varied) != len(set().union(*(set(changes) for changes in roles.values()))):
        raise ValueError("The D-port matrix missed a modeled position")
    record.update(
        status="controlled-dsp-dport-transferred" if args.model else "controlled-dsp-dport-extracted",
        scope="DSP48E1 USE_DPORT, ADREG and DREG with fixed D-plus-A preadder inputs and routed DSP sites",
        positions=len(varied), controlled_frame_masks=compact_masks(varied), exact_frame_matches=list(cases),
        settings_sha256=digest(run / "settings.tsv"), source_sha256=digest(run / "bank.v"),
        checkpoint_sha256=digest(run / "reference.dcp"), route_counts=route_counts(run / "route-status.rpt"),
        bitstreams_sha256={case: digest(stream) for case, stream in streams.items()},
    )
    if args.model:
        record["predictions_sha256"] = digest(run / "predictions.json")
    (run / "dsp-dport-verification.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    print(f"Verified {len(varied)} D-port positions at {len(sites)} DSP sites")


if __name__ == "__main__":
    main()
