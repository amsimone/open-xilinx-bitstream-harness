#!/usr/bin/env python3
"""Plan and verify fixed-route PCI33_3 and LVCMOS33 comparisons."""

import argparse
import csv
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import position, route_counts
from lut_bank import PART, digest
from verify_lut_bank import relative_coordinate, relative_text
from verify_lut_sweep import decode_bits
from verify_ram_reference import compact_masks
import xc7target


FIXTURES = {
    "timing": {"switch0": ("V17", "input"), "switch1": ("V16", "input"), "led": ("U16", "output")},
    "routing": {
        "clk": ("W5", "input"), "switch0": ("V17", "input"), "switch1": ("V16", "input"),
        "led[0]": ("U16", "output"), "led[1]": ("E19", "output"),
        "led[2]": ("U19", "output"), "led[3]": ("V19", "output"),
    },
    "bidir": {f"pad[{index}]": (pin, "bidir") for index, pin in
              enumerate(("V16", "V17", "U15", "U16", "U19", "V19", "E18", "E19", "W4"))},
}


def plan_cases(ports, fixture):
    names = {name: f"{direction}_{pin.lower()}" for name, (pin, direction) in ports.items()}
    if fixture == "routing":
        groups = [set(), *({name} for name in ports), {"clk", "led[1]", "led[2]"},
                  {"switch0", "switch1", "led[0]", "led[3]"}, set(ports)]
    elif fixture == "bidir":
        groups = [set(), *({name} for name in ports), set(list(ports)[::2]), set(list(ports)[1::2]), set(ports)]
    else:
        groups = [{name for index, name in enumerate(ports) if mask & (1 << index)}
                  for mask in range(1 << len(ports))]
    return {"_".join(names[name] for name in ports if name in group) or "baseline": group
            for group in groups}


def layouts(package, database, ports):
    with package.open() as source:
        pinout = {row["pin"]: row for row in csv.DictReader(source)}
    grid = database.grid()
    result = {}
    for name, (pin, direction) in ports.items():
        row = pinout[pin]
        info = grid.gridinfo_at_tilename(row["tile"])
        half = int(row["site"].rsplit("Y", 1)[1]) % 2
        kind = f"{info.tile_type}.{half}.{direction}"
        result[name] = kind, info.bits[BlockType.CLB_IO_CLK]
    return result


def coordinate(geometry, encoded):
    minor, word, bit, value = relative_coordinate(encoded)
    return (f"{geometry.base_address + minor:08x}", geometry.offset + word, bit), value


def save_or_check(path, contents, prepare):
    if prepare and not path.exists():
        path.write_text(contents)
    elif path.read_text() != contents:
        raise ValueError(f"The PCI experiment inputs changed in {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("--fixture", choices=FIXTURES, default="timing")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--census", type=Path, help="Prior whole-bank discovery run for the timing fixture")
    parser.add_argument("--essential-unmapped", type=Path, required=True)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    package = part.with_name("package_pins.csv")
    ports = FIXTURES[args.fixture]
    cases = plan_cases(ports, args.fixture)
    database = Database(str(root), PART)
    windows = layouts(package, database, ports)
    expected_rows = [
        (case, name, pin, "PCI33_3" if name in enabled else "LVCMOS33")
        for case, enabled in cases.items() for name, (pin, _) in ports.items()
    ]
    plan = "case\tport\tstandard\n" + "".join(f"{case}\t{name}\t{mode}\n"
                                             for case, name, _, mode in expected_rows)
    run = args.run
    prepare = args.phase == "prepare"
    if prepare:
        run.mkdir(exist_ok=True)
    save_or_check(run / "plan.tsv", plan, prepare)
    driver = Path(__file__).with_name("io_pci_sweep.tcl")
    record = {
        "part": PART, "fixture": args.fixture, "ports": ports,
        "vivado": "2026.2", "vivado_build": "6713330",
        "checkpoint_sha256": digest(args.checkpoint), "driver_sha256": digest(driver),
        "plan_sha256": digest(run / "plan.tsv"), "package_sha256": digest(package),
        "frame_decoder_part_yaml_sha256": digest(part),
        "essential_unmapped_sha256": digest(args.essential_unmapped),
    }
    predictions = {}
    if args.model:
        model = json.loads(args.model.read_text())
        if model["part"] != PART or model["status"] != "controlled-io-pci-extracted":
            raise ValueError("Expected a verified PCI extraction model for the part")
        for name, (kind, geometry) in windows.items():
            if kind in model["templates"]:
                predictions[name] = dict(coordinate(geometry, encoded) for encoded in model["templates"][kind])
        record["model_sha256"] = digest(args.model)
        record["transferred_port_predictions"] = {
            name: {position(coord): value for coord, value in sorted(prediction.items())}
            for name, prediction in predictions.items()
        }
        if not predictions:
            raise ValueError("The PCI model does not apply to any pins in the transfer")
    save_or_check(run / "experiment.json", json.dumps(record, sort_keys=True, indent=2) + "\n", prepare)
    if prepare:
        print(f"Prepared {len(cases)} PCI cases and {len(predictions)} port predictions")
        return

    settings = run / "settings.tsv"
    with settings.open() as source:
        measured = [(row["case"], row["port"], row["pin"], row["standard"])
                    for row in csv.DictReader(source, delimiter="\t")]
    if measured != expected_rows:
        raise ValueError("The recorded PCI standards and package pins differ from the test matrix")
    bitread = args.openxc7 / "bin/bitread"
    streams = {case: run / f"{case}.bit" for case in cases}
    baseline = decode_bits(bitread, part, streams["baseline"])
    local = {}
    templates = {}
    for case, enabled in cases.items():
        if len(enabled) != 1:
            continue
        name, = enabled
        kind, geometry = windows[name]
        changed = baseline ^ decode_bits(bitread, part, streams[case])
        fields = {coord: int(coord not in baseline) for coord in changed}
        if name in predictions and fields != predictions[name]:
            raise ValueError(f"The transferred PCI control differs at {name}")
        local[name] = fields
        relative = []
        for (frame, word, bit), value in sorted(fields.items()):
            minor, offset = int(frame, 16) - geometry.base_address, word - geometry.offset
            if not 0 <= minor < geometry.frames or not 0 <= offset < geometry.words:
                raise ValueError(f"The PCI control at {name} changed data outside its IOB window")
            relative.append(relative_text((minor, offset, bit, value)))
        if not relative or templates.setdefault(kind, relative) != relative:
            raise ValueError(f"Physical PCI controls disagree for {kind}")
    positions = set().union(*(set(fields) for fields in local.values()))
    if len(positions) != sum(map(len, local.values())):
        raise ValueError("Changing two PCI controls affects a shared frame position")
    held_out = [case for case, enabled in cases.items() if len(enabled) > 1]
    for case in held_out:
        expected = baseline ^ set().union(*(set(local[name]) for name in cases[case]))
        residual = expected ^ decode_bits(bitread, part, streams[case])
        if residual:
            raise ValueError(f"{case} has {len(residual)} unexplained positions, including {position(min(residual))}")

    if args.census:
        if args.fixture != "timing":
            raise ValueError("The discovery run used the timing fixture")
        all_pci = next(case for case, enabled in cases.items() if enabled == set(ports))
        discovery = {"baseline": args.census / "LVCMOS33.bit", all_pci: args.census / "PCI33_3.bit"}
        for case, stream in discovery.items():
            if decode_bits(bitread, part, stream) != decode_bits(bitread, part, streams[case]):
                raise ValueError(f"The independent discovery image differs for {case}")
        census = args.census / "census.tsv"
        with census.open() as source:
            generated = [row["standard"] for row in csv.DictReader(source, delimiter="\t")
                         if row["outcome"] == "generated"]
        record["discovery_census"] = {
            "census_sha256": digest(census), "generated_standards": sorted(generated),
            "bitstreams_sha256": {case: digest(stream) for case, stream in discovery.items()},
        }

    with args.essential_unmapped.open() as source:
        pending = {(row["frame"], int(row["word"]), bit)
                   for row in csv.DictReader(source, delimiter="\t")
                   for bit in range(32) if int(row["essential_mask_without_role"], 16) & (1 << bit)}
    record.update(
        status="controlled-io-pci-transferred" if args.model else "controlled-io-pci-extracted",
        scope="PCI33_3 versus LVCMOS33 per-port changes with fixed placement and physical routes",
        positions=len(positions), templates=templates,
        controlled_frame_masks=compact_masks(positions),
        held_out_results={case: "exact-decoded-frame-data-match" for case in held_out},
        formerly_unattributed_essential_positions={
            ports[name][0]: sorted(map(position, pending & fields.keys()))
            for name, fields in local.items() if pending & fields.keys()
        },
        settings_sha256=digest(settings), route_counts=route_counts(run / "route-status.rpt"),
        bitstreams_sha256={case: digest(path) for case, path in streams.items()},
    )
    (run / "io-pci-verification.json").write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")
    print(f"Verified {len(positions)} PCI positions, including {len(pending & positions)} essential positions")


if __name__ == "__main__":
    main()
