#!/usr/bin/env python3
"""Prepare and verify RAMB36E1 output initialization and mode settings."""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
from random import Random
import subprocess

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import position, route_counts
from generate_ram_bank_probe import number_key
from lut_bank import PART, digest
from verify_lut_bank import relative_coordinate, relative_text
from verify_lut_sweep import decode_bits
from verify_ram_reference import compact_masks
import xc7target


FIELDS = ("INIT_A", "INIT_B", "SRVAL_A", "SRVAL_B")
WIDTH = 36
PORT_MODES = ("WRITE_MODE_A", "WRITE_MODE_B", "RSTREG_PRIORITY_A", "RSTREG_PRIORITY_B")
MODES = ("WRITE_FIRST", "READ_FIRST", "NO_CHANGE")
PRIORITIES = ("RSTREG", "REGCE")
BASE_MODES = (MODES[0], MODES[0], PRIORITIES[0], PRIORITIES[0])
OPTION_NAMES = {(
    field, value): f"{field.lower()}_{value.lower()}"
    for field, choices in zip(PORT_MODES, (MODES[1:], MODES[1:], PRIORITIES[1:], PRIORITIES[1:]))
    for value in choices
}
PLANES = (len(FIELDS) * WIDTH).bit_length()


def site_inventory(path, database):
    with path.open() as source:
        available = {row["site"] for row in csv.DictReader(source, delimiter="\t")
                     if row["site_type"] == "RAMBFIFO36E1" and row["prohibit"] == "0"}
    grid = database.grid()
    sites = {}
    for tile in grid.tiles():
        info = grid.gridinfo_at_tilename(tile)
        for site in available & info.sites.keys():
            if site in sites:
                raise ValueError(f"Multiple tiles claim {site}")
            sites[site] = info.tile_type, info.bits[BlockType.CLB_IO_CLK]
    if not available or sites.keys() != available:
        raise ValueError("Incomplete RAMB36 site geometry")
    return dict(sorted(sites.items(), key=lambda item: number_key(item[0])))


def selected_sites(all_sites, batch):
    if batch:
        return dict(list(all_sites.items())[(batch - 1) * 40:batch * 40])
    representatives = {}
    for site, (kind, _) in all_sites.items():
        representatives.setdefault(kind, site)
    return {site: layout for site, layout in all_sites.items() if site in representatives.values()}


def source_text(sites, *, shared_narrow_inputs=False, widths=None, inactive_ports=None):
    units = [f"""module ram36_output_bank(input wire clk, input wire switch0, input wire switch1, output wire led);
    reg [9:0] address = 0;
    always @(posedge clk) address <= address + 1'b1;
    wire [{len(sites) - 1}:0] outputs;
    assign led = ^outputs;
"""]
    data_template = "{30'b0, {2{switch%d}}}" if shared_narrow_inputs else "{31'b0, switch%d}"
    for index, site in enumerate(sites):
        read_a, write_a, read_b, write_b = widths[site] if widths is not None else (36, 36, 36, 36)
        inactive = inactive_ports.get(site) if inactive_ports else None
        enable_a = "4'b0000" if inactive == "A" else "{4{switch0}}"
        enable_b = "8'b00000000" if inactive == "B" else "{4'b0, {4{switch1}}}"
        outputs = {"A": ("b", "bp"), "B": ("a", "ap"), None: ("a", "b", "ap", "bp")}[inactive]
        observed = ", ".join(f"{port}_{index}" for port in outputs)
        units.append(f"""
    wire [31:0] a_{index}, b_{index};
    wire [3:0] ap_{index}, bp_{index};
    (* DONT_TOUCH = "TRUE", LOC = "{site}" *)
    RAMB36E1 #(
        .RAM_MODE("TDP"), .READ_WIDTH_A({read_a}), .WRITE_WIDTH_A({write_a}),
        .READ_WIDTH_B({read_b}), .WRITE_WIDTH_B({write_b}), .DOA_REG({int(inactive != 'A')}), .DOB_REG({int(inactive != 'B')}),
        .WRITE_MODE_A("WRITE_FIRST"), .WRITE_MODE_B("WRITE_FIRST"),
        .RSTREG_PRIORITY_A("RSTREG"), .RSTREG_PRIORITY_B("RSTREG")
    ) ram_{index} (
        .CLKARDCLK(clk), .CLKBWRCLK(clk), .ENARDEN(1'b1), .ENBWREN(1'b1),
        .ADDRARDADDR({{1'b1, address, 5'b0}}), .ADDRBWRADDR({{1'b1, ~address[9], address[8:0], 5'b0}}),
        .DIADI({data_template % 0}), .DIBDI({data_template % 1}), .DIPADIP(4'b0), .DIPBDIP(4'b0),
        .WEA({enable_a}), .WEBWE({enable_b}),
        .RSTRAMARSTRAM(switch0), .RSTRAMB(switch1),
        .RSTREGARSTREG(switch1), .RSTREGB(switch0), .REGCEAREGCE(switch0), .REGCEB(switch1),
        .CASCADEINA(1'b0), .CASCADEINB(1'b0), .INJECTDBITERR(1'b0), .INJECTSBITERR(1'b0),
        .DOADO(a_{index}), .DOBDO(b_{index}), .DOPADOP(ap_{index}), .DOPBDOP(bp_{index})
    );
    assign outputs[{index}] = ^{{{observed}}};
""")
    return "".join([*units, "endmodule\n"])


def make_cases(sites, transfer):
    zero = (0,) * len(FIELDS)
    cases = {"zero": dict.fromkeys(sites, (zero, BASE_MODES))}
    if transfer:
        cases["all_bits"] = dict.fromkeys(sites, (((1 << WIDTH) - 1,) * len(FIELDS),
                                                   ("NO_CHANGE", "READ_FIRST", "REGCE", "REGCE")))
        cases["mode_swap"] = dict.fromkeys(sites, (zero, ("READ_FIRST", "NO_CHANGE", *BASE_MODES[2:])))
    else:
        for plane in range(PLANES):
            values = tuple(sum(1 << bit for bit in range(WIDTH) if (field * WIDTH + bit + 1) >> plane & 1)
                           for field in range(len(FIELDS)))
            cases[f"plane{plane}"] = dict.fromkeys(sites, (values, BASE_MODES))
        for (field, value), case in OPTION_NAMES.items():
            modes = tuple(value if name == field else base for name, base in zip(PORT_MODES, BASE_MODES))
            cases[case] = dict.fromkeys(sites, (zero, modes))
    rng = Random(341847)
    for index in range(2):
        cases[f"held_out_{index}"] = {site: (tuple(rng.getrandbits(WIDTH) for _ in FIELDS),
                                          (rng.choice(MODES), rng.choice(MODES),
                                           rng.choice(PRIORITIES), rng.choice(PRIORITIES))) for site in sites}
    return cases


def settings_text(cases):
    return "\t".join(("case", "site", *FIELDS, *PORT_MODES)) + "\n" + "".join(
        "\t".join((case, site, *(f"36'h{value:09X}" for value in words), *settings)) + "\n"
        for case, rows in cases.items() for site, (words, settings) in rows.items()
    )


def extract(sites, data):
    windows = {}
    for kind, layout in sites.values():
        for minor in range(layout.frames):
            for word in range(layout.words):
                location = f"{layout.base_address + minor:08x}", layout.offset + word
                if location in windows:
                    raise ValueError(f"RAMB36 output control windows overlap at {location}")
                windows[location] = kind, minor, word
    baseline = data["zero"]
    codes = defaultdict(int)
    for plane in range(PLANES):
        for coord in baseline ^ data[f"plane{plane}"]:
            codes[coord] |= 1 << plane
    templates = {kind: {"bits": {}, "modes": {name: [] for name in OPTION_NAMES.values()}}
                 for kind, _ in sites.values()}
    for coord, code in codes.items():
        if not 1 <= code <= len(FIELDS) * WIDTH or coord[:2] not in windows:
            raise ValueError(f"Unattributed output value change at {position(coord)} with code {code}")
        kind, minor, word = windows[coord[:2]]
        field, bit = divmod(code - 1, WIDTH)
        role = f"{FIELDS[field]}[{bit}]"
        fields = templates[kind]["bits"]
        if role in fields:
            raise ValueError(f"Two physical positions share {kind}/{role}")
        fields[role] = relative_text((minor, word, coord[2], int(coord not in baseline)))
    for case in OPTION_NAMES.values():
        for coord in sorted(baseline ^ data[case]):
            if coord[:2] not in windows:
                raise ValueError(f"A RAM mode changed data outside the RAM control window at {position(coord)}")
            kind, minor, word = windows[coord[:2]]
            templates[kind]["modes"][case].append(relative_text((minor, word, coord[2], int(coord not in baseline))))
    return templates


def translate(sites, templates):
    roles = {}
    for site, (kind, layout) in sites.items():
        data = templates[kind]
        if (data["bits"].keys() != {f"{field}[{bit}]" for field in FIELDS for bit in range(WIDTH)}
                or data["modes"].keys() != set(OPTION_NAMES.values()) or any(not values for values in data["modes"].values())):
            raise ValueError(f"Incomplete RAMB36 output fields for {kind}")
        local = {name: [entry] for name, entry in data["bits"].items()}
        local.update(data["modes"])
        for name, entries in local.items():
            mapped = {}
            for entry in entries:
                minor, word, bit, value = relative_coordinate(entry)
                if not (0 <= minor < layout.frames and 0 <= word < layout.words and 0 <= bit < 32 and value in (0, 1)):
                    raise ValueError(f"Invalid RAMB36 output field at {site}/{name}")
                coord = f"{layout.base_address + minor:08x}", layout.offset + word, bit
                if coord in mapped:
                    raise ValueError(f"Repeated RAMB36 output field at {site}/{name}")
                mapped[coord] = value
            roles[site, name] = mapped
    return roles


def predict(cases, roles):
    expected = {}
    for case, rows in cases.items():
        changed = {}
        for site, (data, modes) in rows.items():
            active = [f"{field}[{bit}]" for field, mask in zip(FIELDS, data)
                      for bit in range(WIDTH) if mask & (1 << bit)]
            active.extend(OPTION_NAMES[key] for key in zip(PORT_MODES, modes) if key in OPTION_NAMES)
            for name in active:
                for coord, value in roles[site, name].items():
                    if coord in changed:
                        raise ValueError(f"Active RAM fields share {position(coord)} in {case}")
                    changed[coord] = value
        expected[case] = changed
    return expected


def prediction_text(predictions):
    result = {case: {position(coord): value for coord, value in entries.items()}
              for case, entries in predictions.items()}
    return json.dumps(result, indent=2, sort_keys=True) + "\n"


def compare_xray(database, sites, roles):
    checked = 0
    differences = []
    for site, (kind, layout) in sites.items():
        mapper = database.get_tile_segbits(kind)
        geometry = {BlockType.CLB_IO_CLK: layout}
        for field in FIELDS:
            for index in range(WIDTH):
                half, half_index = index % 2, WIDTH // 2 - 1 - index // 2
                feature = f"{kind}.RAMB18_Y{half}.Z{field}"
                role = f"{field}[{index}]"
                expected = {(f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32): int(not bit.isset)
                            for _, bit in mapper.feature_to_bits(geometry, feature, half_index)}
                if expected == roles[site, role]:
                    checked += 1
                else:
                    differences.append({"site": site, "field": role, "project_xray": feature,
                                        "half_index": half_index})
    return {"output_value_matches": checked, "differences": differences}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "verify"))
    parser.add_argument("inventory", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--batch", choices=(1, 2), type=int)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if bool(args.model) != bool(args.batch):
        parser.error("Transfer requires both a calibration model and a batch number")
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    run = args.run
    database = Database(str(root), PART)
    sites = selected_sites(site_inventory(args.inventory, database), args.batch)
    cases = make_cases(sites, bool(args.model))
    files = {"bank.v": source_text(sites), "cases.tsv": settings_text(cases)}
    record = {
        "part": PART, "vivado": "2026.2", "vivado_build": "6713330", "sites": list(sites), "batch": args.batch,
        "inventory_sha256": digest(args.inventory), "part_yaml_sha256": digest(part),
        "driver_sha256": digest(Path(__file__).with_name("sweep_hardblock_attributes.tcl")),
    }
    if args.model:
        model = json.loads(args.model.read_text())
        if model["part"] != PART or model["status"] != "controlled-ram36-output-extracted":
            raise ValueError("Expected an extracted RAMB36 output field model")
        templates = model["templates"]
        files["predictions.json"] = prediction_text(predict(cases, translate(sites, templates)))
        record["model_sha256"] = digest(args.model)
    files["experiment.json"] = json.dumps(record, sort_keys=True, indent=2) + "\n"
    if args.phase == "prepare":
        run.mkdir()
        for name, contents in files.items():
            (run / name).write_text(contents)
        print(f"Prepared {len(cases)} output field cases at {len(sites)} RAMB36 sites")
        return
    if (any((run / name).read_text() != contents for name, contents in files.items()) or
            (run / "settings.tsv").read_text() != files["cases.tsv"]):
        raise ValueError("The RAMB36 fixture, saved predictions, or applied settings changed")
    bitread = args.openxc7 / "bin/bitread"
    streams = {case: run / f"{case}.bit" for case in cases}
    data = {case: decode_bits(bitread, part, stream) for case, stream in streams.items()}
    if not args.model:
        templates = extract(sites, data)
        record["templates"] = templates
    roles = translate(sites, templates)
    expected = predict(cases, roles)
    baseline = data["zero"]
    if decode_bits(bitread, part, run / "reference.bit") != baseline:
        raise ValueError("The explicit zero case changed the RAMB36 reference image")
    for case, changes in expected.items():
        residual = baseline ^ data[case] ^ changes.keys()
        if residual:
            raise ValueError(f"{case} differs at {len(residual)} RAM frame positions, including {position(min(residual))}")
        if any((coord in baseline) == bool(value) for coord, value in changes.items()):
            raise ValueError(f"The RAM output field template has incorrect baseline polarity in {case}")
    varied = set().union(*(set(changes) for changes in expected.values()))
    if varied != set().union(*(set(changes) for changes in roles.values())):
        raise ValueError("The RAM output field matrix leaves a modeled position untested")
    field_positions = len(sites) * len(FIELDS) * WIDTH
    if not field_positions < len(varied):
        raise ValueError("RAM value and mode roles must have distinct physical positions")
    record.update(
        status="controlled-ram36-output-transferred" if args.model else "controlled-ram36-output-extracted",
        scope="Registered true dual port RAMB36E1 width-36 output initial and reset values, write modes and reset priorities",
        positions=len(varied), output_value_positions=field_positions,
        controlled_frame_masks=compact_masks(varied), exact_frame_matches=list(cases),
        settings_sha256=digest(run / "settings.tsv"), source_sha256=digest(run / "bank.v"),
        checkpoint_sha256=digest(run / "reference.dcp"), route_counts=route_counts(run / "route-status.rpt"),
        bitstreams_sha256={case: digest(stream) for case, stream in streams.items()},
    )
    if args.model:
        record["predictions_sha256"] = digest(run / "predictions.json")
    else:
        record["project_xray_db"] = subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD"], text=True).strip()
        record["project_xray_comparison"] = compare_xray(database, sites, roles)
    (run / "ram36-output-verification.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    print(f"Verified {len(varied)} RAMB36 output and mode positions at {len(sites)} sites")


if __name__ == "__main__":
    main()
