#!/usr/bin/env python3
"""Generate a placed DSP48E1 bank and its coded or held-out patterns."""

import argparse
import csv
import json
from pathlib import Path
from random import Random

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import position
from lut_bank import PART, digest
from verify_dsp_pattern_reference import FIELDS, WIDTH
from verify_lut_bank import relative_coordinate
import xc7target


TRANSFER_SIZE = 60


def inventory(source, database):
    with source.open() as stream:
        available = {row["site"] for row in csv.DictReader(stream, delimiter="\t")
                     if row["site_type"] == "DSP48E1" and row["prohibit"] == "0"}
    grid = database.grid()
    sites = {}
    for tile in grid.tiles():
        info = grid.gridinfo_at_tilename(tile)
        for site in info.sites.keys() & available:
            if site in sites:
                raise ValueError(f"Multiple tiles contain {site}")
            half = int(site.rsplit("Y", 1)[1]) % 2
            sites[site] = (tile, f"{info.tile_type}.{half}", info.bits[BlockType.CLB_IO_CLK])
    if not available or available != sites.keys():
        raise ValueError("Some placeable DSPs lack frame geometry")
    return dict(sorted(sites.items(), key=lambda item: tuple(map(int, item[0].removeprefix("DSP48_X").split("Y")))))


def coded_sites(sites):
    representatives = {}
    for site, (_, kind, _) in sites.items():
        representatives.setdefault(kind, site)
    return {site: layout for site, layout in sites.items() if site in representatives.values()}


def transfer_sites(sites, batch):
    start = (batch - 1) * TRANSFER_SIZE
    selected = dict(list(sites.items())[start:start + TRANSFER_SIZE])
    if batch < 1 or not selected:
        raise ValueError(f"No DSP sites for transfer batch {batch}")
    return selected


def cases(sites, transfer):
    random = Random(1739)
    holdout = {site: tuple(random.getrandbits(WIDTH) for _ in FIELDS) for site in sites}
    vectors = {"zero": dict.fromkeys(sites, (0, 0))}
    if transfer:
        vectors["ones"] = dict.fromkeys(sites, ((1 << WIDTH) - 1,) * len(FIELDS))
    else:
        stride = len(FIELDS) * WIDTH
        for plane in range((stride * len(sites)).bit_length()):
            vectors[f"plane{plane}"] = {
                site: tuple(sum(1 << bit for bit in range(WIDTH)
                                if (ordinal * stride + field * WIDTH + bit + 1) >> plane & 1)
                            for field in range(len(FIELDS)))
                for ordinal, site in enumerate(sites)
            }
    vectors["held_out"] = holdout
    return vectors


def source_text(sites, *, use_dport=False):
    dport_parameter = '        .USE_DPORT("TRUE"),\n' if use_dport else ""
    d_input = "{24'b0, switch0 ^ switch1}" if use_dport else "25'b0"
    inmode = "5'b00100" if use_dport else "5'b0"
    lines = [
        "module dsp_pattern_bank(input wire clk, input wire switch0, input wire switch1, output wire led);",
        f"    wire [{len(sites) - 1}:0] outputs;",
        "    assign led = ^outputs;",
    ]
    for index, site in enumerate(sites):
        lines.append(f"""
    wire [47:0] product_{index};
    wire match_{index};
    (* DONT_TOUCH = "TRUE", LOC = "{site}" *)
    DSP48E1 #(
        .USE_PATTERN_DETECT("PATDET"), .MASK(48'b0), .PATTERN(48'b0),
{dport_parameter}        .ADREG(0), .DREG(0), .CREG(0), .ALUMODEREG(0), .OPMODEREG(0),
        .INMODEREG(0), .CARRYINREG(0), .CARRYINSELREG(0)
    ) dsp_{index} (
        .CLK(clk),
        .A({{29'b0, switch0}}), .B({{17'b0, switch1}}), .C(48'b0), .D({d_input}),
        .ACIN(30'b0), .BCIN(18'b0), .PCIN(48'b0),
        .OPMODE(7'b0000101), .ALUMODE(4'b0), .INMODE({inmode}),
        .CARRYCASCIN(1'b0), .CARRYIN(1'b0), .CARRYINSEL(3'b0), .MULTSIGNIN(1'b0),
        .CEA1(1'b1), .CEA2(1'b1), .CEB1(1'b1), .CEB2(1'b1),
        .CEC(1'b1), .CED(1'b1), .CEAD(1'b1), .CEALUMODE(1'b1), .CECTRL(1'b1),
        .CEINMODE(1'b1), .CECARRYIN(1'b1), .CEM(1'b1), .CEP(1'b1),
        .RSTA(1'b0), .RSTB(1'b0), .RSTC(1'b0), .RSTD(1'b0),
        .RSTALUMODE(1'b0), .RSTCTRL(1'b0), .RSTINMODE(1'b0), .RSTALLCARRYIN(1'b0),
        .RSTM(1'b0), .RSTP(1'b0),
        .P(product_{index}), .PATTERNDETECT(match_{index})
    );
    assign outputs[{index}] = product_{index}[0] ^ match_{index};""")
    return "\n".join([*lines, "endmodule", ""])


def cases_text(vectors):
    return "case\tsite\tmask\tpattern\n" + "".join(
        f"{case}\t{site}\t{mask:012X}\t{pattern:012X}\n"
        for case, rows in vectors.items() for site, (mask, pattern) in rows.items()
    )


def coordinates(sites, templates):
    roles = {}
    all_positions = set()
    for site, (_, kind, layout) in sites.items():
        fields = {}
        for field, encoded in templates[kind].items():
            minor, word, bit, value = relative_coordinate(encoded)
            if not (0 <= minor < layout.frames and 0 <= word < layout.words and 0 <= bit < 32 and value == 1):
                raise ValueError(f"Invalid DSP field geometry at {site}")
            coord = (f"{layout.base_address + minor:08x}", layout.offset + word, bit)
            if coord in all_positions:
                raise ValueError(f"DSP field aliases another role at {site}")
            all_positions.add(coord)
            fields[field] = coord
        if fields.keys() != {f"{name}[{bit}]" for name in FIELDS for bit in range(WIDTH)}:
            raise ValueError(f"Incomplete DSP fields at {site}")
        roles[site] = fields
    return roles


def predicted(roles, values):
    return {roles[site][f"{name}[{bit}]"] for site, row in values.items()
            for name, value in zip(FIELDS, row) for bit in range(WIDTH) if value >> bit & 1}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--batch", type=int, default=1, help="One-based transfer batch")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    database = Database(str(root), PART)
    device_sites = inventory(args.inventory, database)
    sites = transfer_sites(device_sites, args.batch) if args.model else coded_sites(device_sites)
    vectors = cases(sites, args.model is not None)
    files = {"bank.v": source_text(sites), "cases.tsv": cases_text(vectors)}
    record = {
        "part": PART, "mode": "transfer" if args.model else "extract",
        "inventory_sha256": digest(args.inventory), "frame_decoder_part_yaml_sha256": digest(part),
        "driver_sha256": digest(Path(__file__).with_name("dsp_pattern_bank_sweep.tcl")),
        "sites": list(sites), "positions": len(sites) * len(FIELDS) * WIDTH,
    }
    if args.model:
        model = json.loads(args.model.read_text())
        if model["part"] != PART or model["status"] != "controlled-dsp-bank-extracted":
            raise ValueError("Expected the extracted Basys 3 DSP bank model")
        roles = coordinates(sites, model["templates"])
        files["predicted.json"] = json.dumps(
            {case: sorted(map(position, predicted(roles, values))) for case, values in vectors.items()},
            sort_keys=True, indent=2) + "\n"
        record["model_sha256"] = digest(args.model)
        record["batch"] = args.batch
    args.run.mkdir()
    for name, contents in files.items():
        (args.run / name).write_text(contents)
    record["files_sha256"] = {name: digest(args.run / name) for name in files}
    (args.run / "experiment.json").write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")
    print(f"Prepared {len(vectors)} cases at {len(sites)} DSP sites for {record['mode']}")


if __name__ == "__main__":
    main()
