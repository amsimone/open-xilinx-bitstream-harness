#!/usr/bin/env python3
"""Rebuild a routed OpenXC7 DSP pipeline with the accepted register assignments."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from prjxray.db import Database

from compare_fasm_replay import position, route_counts
from dsp_pattern_bank import inventory
from dsp_register_bank import (A_COMPONENTS, BINARY, B_COMPONENTS, FIELDS, coordinates,
                               predict, render_cases, serialized)
from lut_bank import PART, digest
from verify_lut_sweep import decode_bits
from verify_pci_assembly import apply_controls
import xc7target


LANE_MODES = ((0, 0), (1, 1), (2, 1), (2, 2))


def build_sites(routed, available):
    design = json.loads(routed.read_text())
    sites = {}
    settings = {}
    for cell in design["modules"]["top"]["cells"].values():
        if cell["type"] != "DSP48E1_DSP48E1":
            continue
        site, primitive = cell["attributes"]["NEXTPNR_BEL"].split("/")
        values = cell["parameters"]
        if (primitive != "DSP48E1" or site in sites or values.get("USE_DPORT") != "FALSE"
                or values.get("USE_PATTERN_DETECT") != "PATDET"):
            raise ValueError(f"Unsupported DSP pipeline placement or datapath at {site}")
        sites[site] = available[site]
        settings[site] = tuple(int(values[name], 2) for name in FIELDS)
    if len(sites) != 4 or len({values[:4] for values in settings.values()}) != len(sites):
        raise ValueError("Expected four uniquely configured DSP lanes in the held-out routed fixture")
    return sites, settings


def components(settings):
    chosen = []
    for mode, groups in ((settings[:2], A_COMPONENTS), (settings[2:4], B_COMPONENTS)):
        if mode != LANE_MODES[0]:
            chosen.append(groups[LANE_MODES.index(mode) - 1])
    if any(value not in (0, 1) for value in settings[4:]):
        raise ValueError("A DSP register selector must be binary")
    return tuple(chosen + [name.lower() for name, value in zip(BINARY, settings[4:]) if value])


def expected_controls(sites, cases, roles):
    baseline = {site: {} for site in sites}
    for (site, _), changes in roles.items():
        for coord, value in changes.items():
            if baseline[site].setdefault(coord, 1 - value) != 1 - value:
                raise ValueError(f"Inconsistent baseline polarity at {position(coord)}")
    differences = predict(cases, roles)["selected"]
    selected = {site: {coord: differences.get(coord, value) for coord, value in controls.items()}
                for site, controls in baseline.items()}
    flat = {coord: value for controls in baseline.values() for coord, value in controls.items()}
    if len(flat) != sum(len(controls) for controls in baseline.values()):
        raise ValueError("The modeled DSP sites share register coordinates")
    return baseline, selected, differences


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "verify"))
    parser.add_argument("build", type=Path)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("model", type=Path)
    parser.add_argument("codec", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    build, run = args.build, args.run
    driver = Path(__file__).with_name("dsp_register_reference.tcl")
    sweep = driver.with_name("dsp_register_bank_sweep.tcl")
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    ledger = build / "feature-ledger.tsv"
    model = json.loads(args.model.read_text())
    if model["part"] != PART or model["status"] != "controlled-dsp-register-bank-extracted":
        raise ValueError("Expected the accepted register calibration model")
    available = inventory(args.inventory, Database(str(root), PART))
    sites, settings = build_sites(build / "routed.json", available)
    cases = {"zero": dict.fromkeys(sites, ()),
             "selected": {site: components(regs) for site, regs in settings.items()}}
    baseline, targets, differences = expected_controls(sites, cases, coordinates(sites, model["templates"]))
    files = {
        "placements.tsv": "site\tAREG\tACASCREG\tBREG\tBCASCREG\n" + "".join(
            "\t".join((site, *map(str, regs[:4]))) + "\n" for site, regs in settings.items()),
        "cases.tsv": render_cases(cases),
        "targets.json": json.dumps(serialized(targets), sort_keys=True, indent=2) + "\n",
    }
    open_stream = build / "design.bit"
    record = {
        "part": PART, "vivado": "2026.2", "vivado_build": "6713330",
        "model_sha256": digest(args.model), "inventory_sha256": digest(args.inventory),
        "part_yaml_sha256": digest(part), "reference_driver_sha256": digest(driver),
        "sweep_driver_sha256": digest(sweep), "open_artifacts_sha256": {
            path.name: digest(path) for path in (open_stream, ledger, build / "routed.json",
                                                  build / "source.v", build / "constraints.xdc")},
    }
    files["experiment.json"] = json.dumps(record, sort_keys=True, indent=2) + "\n"
    if args.phase == "prepare":
        run.mkdir()
        for name, contents in files.items():
            (run / name).write_text(contents)
        print(f"Recorded the routed DSP register predictions at {len(sites)} held-out sites")
        return
    if any((run / name).read_text() != contents for name, contents in files.items()) or (
            (run / "settings.tsv").read_text() != files["cases.tsv"]):
        raise ValueError("The routed fixture or reference settings differ from the pre-recorded plan")

    bitread = args.openxc7 / "bin/bitread"
    open_bits = decode_bits(bitread, part, open_stream)
    reference_zero = decode_bits(bitread, part, run / "zero.bit")
    reference = decode_bits(bitread, part, run / "selected.bit")
    if (reference ^ reference_zero) != differences.keys() or any(
            (coord in reference_zero) != bool(want) for controls in baseline.values() for coord, want in controls.items()):
        raise ValueError("The complete fixed-route Vivado register transition differs from the recorded model")
    corrections = {site: {coord: value for coord, value in controls.items() if (coord in open_bits) != bool(value)}
                   for site, controls in targets.items()}
    selected_sites = [site for site, changes in corrections.items() if changes]
    codec = args.codec.resolve()
    export = driver.parent.parent / "openxc7/export-part-layout.py"
    subprocess.run([sys.executable, export, part, run / "layout.txt"], check=True)
    subprocess.run([codec, "payload", open_stream, run / "open.bin"], check=True)
    subprocess.run([codec, "assemble-basys3", run / "layout.txt", ledger, run / "unchanged.bin"], check=True)
    if (run / "open.bin").read_bytes() != (run / "unchanged.bin").read_bytes():
        raise ValueError("The blank overlay failed to reproduce the original OpenXC7 payload")
    apply_controls(ledger, run / "corrected-ledger.tsv", selected_sites, corrections,
                   feature_suffix="DSP48E1.REGISTER_CONTROL", tile_type="DSP")
    payload = run / "corrected.bin"
    subprocess.run([codec, "assemble-basys3", run / "layout.txt", run / "corrected-ledger.tsv", payload], check=True)
    actual = decode_bits(bitread, part, payload)
    expected_changes = set().union(*(set(changes) for changes in corrections.values()))
    if (actual ^ open_bits) != expected_changes or any(
            (coord in actual) != (coord in reference) for controls in targets.values() for coord in controls):
        raise ValueError("The corrected open build differs from the verified register assignments")
    record.update(
        status="held-out-dsp-register-assembly-verified", sites=list(sites),
        verified_positions=sum(len(values) for values in targets.values()),
        vivado_frame_delta_positions=len(differences), corrected_open_positions=serialized(corrections),
        routes=route_counts(run / "route-status.rpt"),
        checkpoint_sha256=digest(run / "reference.dcp"), codec_sha256=digest(codec),
        artifact_sha256={name: digest(run / name) for name in (*files, "zero.bit", "selected.bit",
                                                               "corrected.bin", "corrected-ledger.tsv")},
    )
    (run / "dsp-register-assembly-verification.json").write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")
    print(f"Matched all {record['verified_positions']} held-out register positions, correcting {len(expected_changes)}")


if __name__ == "__main__":
    main()
