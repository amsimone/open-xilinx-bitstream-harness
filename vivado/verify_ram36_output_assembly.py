#!/usr/bin/env python3
"""Apply calibrated RAMB36 output controls to an OpenXC7 build ledger."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from prjxray.db import Database

from compare_fasm_replay import position, route_counts
from lut_bank import PART, digest
from ram36_output_bank import BASE_MODES, FIELDS, MODES, PORT_MODES, PRIORITIES, WIDTH
from ram36_output_bank import predict, settings_text, site_inventory, translate
from verify_lut_sweep import decode_bits
from verify_pci_assembly import apply_controls
import xc7target


def routed_settings(build, available):
    cells = json.loads((build / "routed.json").read_text())["modules"]["top"]["cells"]
    sites, settings = {}, {}
    fixed = {"READ_WIDTH_A": 36, "READ_WIDTH_B": 36, "WRITE_WIDTH_A": 36, "WRITE_WIDTH_B": 36,
             "DOA_REG": 1, "DOB_REG": 1}
    for name, cell in cells.items():
        if not cell["type"].startswith("RAMB36E1"):
            continue
        params = cell["parameters"]
        site = cell["attributes"]["NEXTPNR_BEL"].split("/", 1)[0]
        ecc = (params.get(field, "FALSE") for field in ("EN_ECC_READ", "EN_ECC_WRITE"))
        if (params.get("RAM_MODE", "TDP") != "TDP" or site in sites or
                any(int(params.get(field, "0"), 2) != value for field, value in fixed.items()) or
                any(params.get(field, "NONE") != "NONE" for field in ("RAM_EXTENSION_A", "RAM_EXTENSION_B")) or
                any(value != "FALSE" and set(value) != {"0"} for value in ecc)):
            raise ValueError(f"Unsupported registered width-36 TDP configuration for {name} at {site}")
        words = tuple(int(params.get(field, "0"), 2) for field in FIELDS)
        modes = tuple(params.get(field, default) for field, default in zip(PORT_MODES, BASE_MODES))
        if any(not 0 <= value < (1 << WIDTH) for value in words) or any(
                mode not in allowed for mode, allowed in zip(modes, (MODES, MODES, PRIORITIES, PRIORITIES))):
            raise ValueError(f"Invalid RAMB36 output attribute at {site}")
        sites[site] = available[site]
        settings[site] = words, modes
    if not sites:
        raise ValueError("The routed build has no supported RAMB36E1 cells")
    return sites, settings


def registered_fields(sites, cases, roles):
    baseline = {site: {} for site in sites}
    for (site, _), mapping in roles.items():
        for coord, value in mapping.items():
            if baseline[site].setdefault(coord, 1 - value) != 1 - value:
                raise ValueError(f"Inconsistent RAM baseline polarity at {position(coord)}")
    delta = predict(cases, roles)["selected"]
    targets = {site: {coord: delta.get(coord, value) for coord, value in local.items()}
               for site, local in baseline.items()}
    return baseline, targets, delta


def serial(values):
    return {site: {position(coord): value for coord, value in fields.items()} for site, fields in values.items()}


def assemble(args, part, targets):
    build, run = args.build, args.run
    ledger, stream = build / "feature-ledger.tsv", build / "design.bit"
    bitread = args.openxc7 / "bin/bitread"
    original = decode_bits(bitread, part, stream)
    corrections = {site: {coord: value for coord, value in fields.items() if (coord in original) != bool(value)}
                   for site, fields in targets.items()}
    codec = args.codec.resolve()
    export = Path(__file__).resolve().parent.parent / "openxc7/export-part-layout.py"
    layout = run / "layout.txt"
    subprocess.run([sys.executable, export, part, layout], check=True)
    subprocess.run([codec, "payload", stream, run / "original.bin"], check=True)
    subprocess.run([codec, "assemble-basys3", layout, ledger, run / "unchanged.bin"], check=True)
    if (run / "original.bin").read_bytes() != (run / "unchanged.bin").read_bytes():
        raise ValueError("The original feature ledger did not reproduce the OpenXC7 payload")
    patched = run / "corrected-ledger.tsv"
    apply_controls(ledger, patched, [site for site, fields in corrections.items() if fields], corrections,
                   feature_suffix="RAMB36E1.OUTPUT_CONTROL", tile_type="BRAM")
    payload = run / "corrected.bin"
    subprocess.run([codec, "assemble-basys3", layout, patched, payload], check=True)
    actual = decode_bits(bitread, part, payload)
    expected_changes = set().union(*(set(fields) for fields in corrections.values()))
    if ((actual ^ original) != expected_changes or any(
            (coord in actual) != bool(value) for fields in targets.values() for coord, value in fields.items())):
        raise ValueError("The corrected payload differs from the modeled RAM output settings")
    return corrections, actual


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "verify", "overlay"))
    parser.add_argument("build", type=Path)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("model", type=Path)
    parser.add_argument("codec", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    run, build = args.run, args.build
    model = json.loads(args.model.read_text())
    if model["part"] != PART or model["status"] != "controlled-ram36-output-extracted":
        raise ValueError("Expected a verified RAMB36 output control model")
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    available = site_inventory(args.inventory, Database(str(root), PART))
    sites, settings = routed_settings(build, available)
    cases = {"zero": dict.fromkeys(sites, ((0,) * len(FIELDS), BASE_MODES)), "selected": settings}
    baseline, targets, delta = registered_fields(sites, cases, translate(sites, model["templates"]))
    drivers = Path(__file__).absolute().parent
    record = {
        "part": PART, "sites": list(sites), "model_sha256": digest(args.model), "part_yaml_sha256": digest(part),
        "inventory_sha256": digest(args.inventory), "codec_sha256": digest(args.codec),
        "reference_driver_sha256": digest(drivers / "hardblock_probe.tcl"),
        "sweep_driver_sha256": digest(drivers / "sweep_hardblock_attributes.tcl"),
        "open_artifacts_sha256": {name: digest(build / name) for name in (
            "design.bit", "feature-ledger.tsv", "routed.json", "source.v", "constraints.xdc")},
    }
    files = {
        "experiment.json": json.dumps(record, indent=2, sort_keys=True) + "\n",
        "targets.json": json.dumps(serial(targets), indent=2, sort_keys=True) + "\n",
        "cases.tsv": settings_text(cases),
    }
    if args.phase in ("prepare", "overlay"):
        run.mkdir()
        for file, contents in files.items():
            (run / file).write_text(contents)
        if args.phase == "prepare":
            print(f"Recorded the RAMB36 output field prediction for {', '.join(sites)}")
            return
    if args.phase == "verify":
        if len(sites) != 1 or any((run / file).read_text() != contents for file, contents in files.items()) or (
                (run / "settings.tsv").read_text() != files["cases.tsv"]):
            raise ValueError("The held-out one-site fixture or applied RAM settings differ from the recorded plan")
        bitread = args.openxc7 / "bin/bitread"
        zero = decode_bits(bitread, part, run / "zero.bit")
        selected = decode_bits(bitread, part, run / "selected.bit")
        if ((zero ^ selected) != delta.keys() or selected != decode_bits(bitread, part, run / "reference.bit") or
                any((coord in zero) != bool(value) for fields in baseline.values() for coord, value in fields.items())):
            raise ValueError("The complete held-out Vivado frame data differs from the predicted RAM output settings")
        record.update(
            vivado="2026.2", vivado_build="6713330", vivado_frame_delta_positions=len(delta),
            vivado_checkpoint_sha256=digest(run / "reference.dcp"), routes=route_counts(run / "route-status.rpt"),
            vivado_streams_sha256={name: digest(run / name) for name in ("zero.bit", "selected.bit", "reference.bit")},
        )
    corrections, actual = assemble(args, part, targets)
    if args.phase == "verify" and any(
            (coord in actual) != (coord in selected) for fields in targets.values() for coord in fields):
        raise ValueError("The corrected open payload differs from Vivado at a modeled RAM position")
    record.update(
        status="held-out-ram36-output-assembly-verified" if args.phase == "verify" else "ram36-output-overlay-built",
        positions=sum(len(fields) for fields in targets.values()), corrected_open_positions=serial(corrections),
        artifacts_sha256={name: digest(run / name) for name in (*files, "corrected.bin", "corrected-ledger.tsv")},
    )
    (run / "ram36-output-assembly.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    checked = "Verified" if args.phase == "verify" else "Applied"
    print(f"{checked} {record['positions']} RAMB36 output assignments, correcting {sum(map(len, corrections.values()))}")


if __name__ == "__main__":
    main()
