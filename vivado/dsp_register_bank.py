#!/usr/bin/env python3
"""Prepare or verify DSP register settings at fixed DSP48E1 placements."""

import argparse
import json
from pathlib import Path
from random import Random
import re
import subprocess

from prjxray.db import Database

from compare_fasm_replay import position, route_counts
from dsp_pattern_bank import coded_sites, inventory, transfer_sites
from lut_bank import PART, digest
from verify_lut_bank import relative_coordinate, relative_text
from verify_lut_sweep import decode_bits
from verify_ram_reference import compact_masks
import xc7target


BINARY = ("ADREG", "ALUMODEREG", "CARRYINREG", "CARRYINSELREG", "CREG", "DREG",
          "INMODEREG", "MREG", "OPMODEREG", "PREG")
FIELDS = ("AREG", "ACASCREG", "BREG", "BCASCREG", *BINARY)
BASELINE = (0, 0, 0, 0, *([0] * len(BINARY)))
COMPONENTS = {
    "areg1": {"AREG": 1, "ACASCREG": 1}, "areg2c1": {"AREG": 2, "ACASCREG": 1},
    "areg2c2": {"AREG": 2, "ACASCREG": 2}, "breg1": {"BREG": 1, "BCASCREG": 1},
    "breg2c1": {"BREG": 2, "BCASCREG": 1}, "breg2c2": {"BREG": 2, "BCASCREG": 2},
    **{name.lower(): {name: 1} for name in BINARY},
}
A_COMPONENTS = ("areg1", "areg2c1", "areg2c2")
B_COMPONENTS = ("breg1", "breg2c1", "breg2c2")
BINARY_COMPONENTS = tuple(name.lower() for name in BINARY)


def vector(groups):
    settings = dict(zip(FIELDS, BASELINE))
    for group in groups:
        settings.update(COMPONENTS[group])
    return tuple(settings.values())


def make_cases(sites, transfer):
    cases = {"zero": dict.fromkeys(sites, ())}
    if transfer:
        for index in range(3):
            cases[f"all_settings_{index}"] = {
                site: (A_COMPONENTS[(index + ordinal) % 3], B_COMPONENTS[(index + 2 * ordinal) % 3],
                       *(name for bit, name in enumerate(BINARY_COMPONENTS) if (bit + ordinal) % 3 == index))
                for ordinal, site in enumerate(sites)
            }
    else:
        for name in COMPONENTS:
            cases[name] = dict.fromkeys(sites, (name,))
    random = Random(24077)
    for index in range(2):
        cases[f"held_out_{index}"] = {
            site: tuple(group for group in (random.choice((None, *A_COMPONENTS)),
                                             random.choice((None, *B_COMPONENTS))) if group)
            + tuple(name for name in BINARY_COMPONENTS if random.getrandbits(1))
            for site in sites
        }
    return cases


def render_cases(cases):
    return "\t".join(("case", "site", *FIELDS)) + "\n" + "".join(
        "\t".join((case, site, *map(str, vector(components)))) + "\n"
        for case, rows in cases.items() for site, components in rows.items()
    )


def coordinates(sites, templates):
    roles = {}
    for site, (_, kind, layout) in sites.items():
        if templates[kind].keys() != COMPONENTS.keys():
            raise ValueError(f"Incomplete DSP register vector at {site}")
        for group, changes in templates[kind].items():
            fields = {}
            for encoded in changes:
                minor, word, bit, value = relative_coordinate(encoded)
                first_word = int(kind[-1]) * 5
                if not (0 <= minor < layout.frames and first_word <= word < first_word + 5
                        and word < layout.words and 0 <= bit < 32):
                    raise ValueError(f"Invalid coordinate geometry for {group} at {site}")
                coord = (f"{layout.base_address + minor:08x}", layout.offset + word, bit)
                fields[coord] = value
            roles[site, group] = fields
    return roles


def predict(cases, roles):
    predictions = {}
    for case, settings in cases.items():
        changed = {}
        for site, components in settings.items():
            for group in components:
                for coord, value in roles[site, group].items():
                    if coord in changed:
                        raise ValueError(f"Combined DSP register settings share {position(coord)}")
                    changed[coord] = value
        predictions[case] = changed
    return predictions


def plan(args, sites, cases, record):
    run = args.run
    run.mkdir()
    (run / "cases.tsv").write_text(render_cases(cases))
    record["matrix_sha256"] = digest(run / "cases.tsv")
    if args.model:
        model = json.loads(args.model.read_text())
        if model["part"] != PART or model["status"] != "controlled-dsp-register-bank-extracted":
            raise ValueError("Expected an accepted DSP register model")
        predictions = predict(cases, coordinates(sites, model["templates"]))
        (run / "predictions.json").write_text(json.dumps(serialized(predictions), sort_keys=True, indent=2) + "\n")
        record.update(model_sha256=digest(args.model), predictions_sha256=digest(run / "predictions.json"))
    (run / "experiment.json").write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")
    print(f"Prepared {len(cases)} DSP register images at {len(sites)} sites")


def serialized(cases):
    return {case: {position(coord): value for coord, value in changes.items()} for case, changes in cases.items()}


def extract(sites, baseline, measurements):
    windows = {}
    for _, kind, layout in sites.values():
        lower = layout.offset + int(kind[-1]) * 5
        for minor in range(layout.frames):
            for word in range(lower, lower + 5):
                key = (f"{layout.base_address + minor:08x}", word)
                if key in windows:
                    raise ValueError(f"DSP extraction windows overlap at {key}")
                windows[key] = (kind, minor, word - layout.offset)
    templates = {kind: {group: [] for group in COMPONENTS} for _, kind, _ in sites.values()}
    for group in COMPONENTS:
        for frame, word, bit in sorted(baseline ^ measurements[group]):
            window = windows.get((frame, word))
            if window is None:
                raise ValueError(f"The {group} change extended beyond the DSP half windows")
            kind, minor, local_word = window
            templates[kind][group].append(relative_text(
                (minor, local_word, bit, int((frame, word, bit) not in baseline))))
    return templates


def xray_register_features(settings):
    config = dict(zip(FIELDS, settings))
    features = [f"Z{name}" for name in BINARY if not config[name]]
    for lane in ("A", "B"):
        stages, cascade = config[f"{lane}REG"], config[f"{lane}CASCREG"]
        if stages != 1:
            features.append(f"{lane}REG_{stages}")
        # The pinned nextpnr emitter writes this feature when CASCREG is zero.
        if not cascade:
            features.append(f"Z{lane}REG_2_{lane}CASCREG_1")
    return features


def xray_comparison(database, sites, roles):
    grid = database.grid()
    matches = 0
    residuals = []
    for site, (tile, kind, _) in sites.items():
        tile_type, half = kind.split(".")
        prefix = f"{tile_type}.DSP48.DSP_{half}."
        bits = grid.gridinfo_at_tilename(tile).bits
        mapper = grid.get_tile_segbits_at_tilename(tile)
        feature_bits = {}
        for feature in set(xray_register_features(BASELINE)).union(*(
                xray_register_features(vector((name,))) for name in COMPONENTS)):
            feature_bits[feature] = {(f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32)
                                     for _, bit in mapper.feature_to_bits(bits, prefix + feature, 0)
                                     if bit.isset}
        baseline = set().union(*(feature_bits[name] for name in xray_register_features(BASELINE)))
        for name in COMPONENTS:
            enabled = xray_register_features(vector((name,)))
            active = set().union(*(feature_bits[feature] for feature in enabled))
            measured = roles[site, name]
            expected = {coord: int(coord in active) for coord in active ^ baseline}
            differing = {position(coord): {"vivado": measured.get(coord), "project_xray": expected.get(coord)}
                         for coord in measured.keys() | expected.keys() if measured.get(coord) != expected.get(coord)}
            if differing:
                residuals.append({"site": site, "component": name, "positions": differing})
            else:
                matches += 1
    return {"signed_component_matches": matches, "differences": residuals}


def verify(args, sites, cases, record, part, database):
    run = args.run
    manifest = json.loads((run / "experiment.json").read_text())
    if any(manifest[key] != value for key, value in record.items()) or (
            manifest["matrix_sha256"] != digest(run / "cases.tsv") or
            (run / "settings.tsv").read_text() != render_cases(cases)):
        raise ValueError("The routed DSP inputs or applied register matrix differ from the recorded plan")
    bitread = args.openxc7 / "bin/bitread"
    streams = {case: run / f"{case}.bit" for case in cases}
    measurements = {case: decode_bits(bitread, part, stream) for case, stream in streams.items()}
    baseline = measurements["zero"]
    if args.model:
        predictions_path = run / "predictions.json"
        if manifest["model_sha256"] != digest(args.model) or manifest["predictions_sha256"] != digest(predictions_path):
            raise ValueError("The DSP register predictions or source model changed")
        templates = json.loads(args.model.read_text())["templates"]
    else:
        templates = extract(sites, baseline, measurements)
        record["templates"] = templates
    roles = coordinates(sites, templates)
    predictions = predict(cases, roles)
    if args.model and serialized(predictions) != json.loads(predictions_path.read_text()):
        raise ValueError("Cannot reproduce the recorded DSP register predictions")

    for case, observed in measurements.items():
        changes = predictions[case]
        if any((coord in baseline) == bool(value) for coord, value in changes.items()):
            raise ValueError(f"Baseline polarity disagrees with the register template in {case}")
        residual = observed ^ baseline ^ changes.keys()
        if residual:
            raise ValueError(f"{case} differs at {len(residual)} frame positions including {position(min(residual))}")
    positions = set().union(*(set(delta) for delta in predictions.values()))
    if not positions or positions != set().union(*(set(delta) for delta in roles.values())):
        raise ValueError("The DSP tests do not cover all modeled positions")
    elapsed = re.findall(r"^write_bitstream: Time \(s\): cpu = [\d:]+ ; elapsed = ([\d:]+)",
                         (run / "console.log").read_text(), re.M)
    record.update(
        status="controlled-dsp-register-bank-transferred" if args.model else "controlled-dsp-register-bank-extracted",
        positions=len(positions), controlled_frame_masks=compact_masks(positions),
        scope="Fixed-route DSP pipeline register and A/B cascade controls with USE_DPORT false and PATDET enabled",
        components=COMPONENTS, sites=list(sites),
        settings_sha256=digest(run / "settings.tsv"),
        bitstreams_sha256={case: digest(stream) for case, stream in streams.items()},
        exact_decoded_frame_matches=list(cases), vivado_bitstream_elapsed=elapsed,
        route_counts=route_counts(run / "route-status.rpt"),
    )
    if args.model:
        record.update(model_sha256=manifest["model_sha256"], predictions_sha256=manifest["predictions_sha256"])
    else:
        record["project_xray_db"] = subprocess.check_output(
            ["git", "-C", str(part.parent.parent), "rev-parse", "HEAD"], text=True).strip()
        record["nextpnr_project_xray_comparison"] = xray_comparison(database, sites, roles)
        record["components_without_frame_change_by_kind"] = {
            kind: [name for name, changes in groups.items() if not changes] for kind, groups in templates.items()
        }
    (run / "dsp-register-bank-verification.json").write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")
    print(f"Verified {len(positions)} register positions at {len(sites)} DSP sites")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "verify"))
    parser.add_argument("inventory", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--batch", type=int, choices=(1, 2))
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if bool(args.model) != bool(args.batch):
        parser.error("Transfer requires both the accepted pilot model and the batch number")
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    database = Database(str(root), PART)
    all_sites = inventory(args.inventory, database)
    sites = transfer_sites(all_sites, args.batch) if args.model else coded_sites(all_sites)
    cases = make_cases(sites, bool(args.model))
    record = {
        "part": PART, "vivado": "2026.2", "vivado_build": "6713330", "batch": args.batch,
        "inventory_sha256": digest(args.inventory), "frame_decoder_part_yaml_sha256": digest(part),
        "driver_sha256": digest(Path(__file__).with_name("dsp_register_bank_sweep.tcl")),
        "checkpoint_sha256": digest(args.checkpoint), "sites": list(sites),
    }
    if args.phase == "prepare":
        plan(args, sites, cases, record)
    else:
        verify(args, sites, cases, record, part, database)


if __name__ == "__main__":
    main()
