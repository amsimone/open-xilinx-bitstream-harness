#!/usr/bin/env python3
"""Verify the DDR ISERDES expansion widths on two Basys 3 differential pairs."""

import argparse
import csv
import json
from pathlib import Path
import re

from prjxray.db import Database

from compare_fasm_replay import route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream, write_files
from verify_io_differential_slots import changes, to_absolute
from verify_io_iserdes_width import check_width, width_fields
from verify_mmcm_divider import fields as divider_fields
from verify_ram_reference import compact_masks
import xc7target


PROFILES = {
    "bank14": ("V16", "V17", "LIOI3_X0Y11", "ILOGIC_X0Y12", "ILOGIC_X0Y11"),
    "bank34": ("R3", "T3", "RIOI3_X43Y45", "ILOGIC_X1Y46", "ILOGIC_X1Y45"),
}


def inputs(profile):
    positive, negative, *_ = PROFILES[profile]
    constraints = (
        "set_property -dict {PACKAGE_PIN W5 IOSTANDARD LVCMOS33} [get_ports clk]\n"
        f"set_property -dict {{PACKAGE_PIN {positive} IOSTANDARD LVDS_25}} [get_ports serial_p]\n"
        f"set_property -dict {{PACKAGE_PIN {negative} IOSTANDARD LVDS_25}} [get_ports serial_n]\n"
        "set_property -dict {PACKAGE_PIN U15 IOSTANDARD LVCMOS33} [get_ports control]\n"
        "set_property -dict {PACKAGE_PIN U16 IOSTANDARD LVCMOS33} [get_ports led]\n"
        "create_clock -period 10.000 [get_ports clk]\n"
    )
    if profile == "bank34":
        constraints += "set_property LOC MMCME2_ADV_X1Y0 [get_cells clocks]\n"
    return {"pins.xdc": constraints, "probe.v": Path(__file__).with_name("io_iserdes_expansion.v").read_text(),
            "fixed-width.tcl": Path(__file__).with_name("io_iserdes_expansion_width.tcl").read_text()}


def open_inputs(profile, width):
    native = inputs(profile)
    source = native["probe.v"].replace("DATA_WIDTH(10)", f"DATA_WIDTH({width})")
    source = source.replace("CLKOUT1_DIVIDE(50)", f"CLKOUT1_DIVIDE({width * 5})")
    unused = r"\s*\.(DDLY|OFB|CLKDIVP|OCLK|OCLKB|DYNCLKDIVSEL|DYNCLKSEL|SHIFTIN1|SHIFTIN2)\(1'b0\),"
    source = re.sub(unused, "", source)
    constraints = native["pins.xdc"].replace("set_property LOC MMCME2_ADV_X1Y0 [get_cells clocks]\n", "")
    constraints += "set_property BEL MMCME2_ADV_X1Y0/MMCME2_ADV [get_cells clocks]\n"
    return {"source.v": source, "constraints.xdc": constraints}


def assigned_fields(grid, tile, width):
    local = width_fields(grid, tile, "DDR", width)
    info = grid.gridinfo_at_tilename(tile)
    mapper = grid.get_tile_segbits_at_tilename(tile)
    for index, mode in enumerate(("MASTER", "SLAVE")):
        name = f"{info.tile_type}.ILOGIC_Y{index}.ISERDES.MODE.{mode}"
        (_, bit), = mapper.feature_to_bits(info.bits, name)
        coordinate = f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32
        if coordinate in local:
            raise ValueError(f"Mode {name} overlaps a width field")
        local[coordinate] = bit.isset
    clock = divider_fields(grid, width * 5)
    if local.keys() & clock.keys():
        raise ValueError("The MMCM and ILOGIC fields overlap")
    return local | clock


def verify(run, openxc7, part, profile, assignments, delta):
    _, _, tile, master, slave = PROFILES[profile]
    with (run / "effective.tsv").open() as source:
        effective = list(csv.DictReader(source, delimiter="\t"))
    sites = {row["mode"]: row["site"] for row in effective if row["bel"] == "ISERDESE2.ISERDESE2"}
    if len(effective) != 2 or sites != {"MASTER": master, "SLAVE": slave}:
        raise ValueError(f"The placed ISERDES pair differs from the expected {tile} sites")
    routes = [route_counts(run / name) for name in ("route-status.rpt", "ddr14-route.rpt")]
    if routes[0] != routes[1] or routes[0]["nets with routing errors"]:
        raise ValueError("The two widths have different route status")
    streams = {width: run / name for width, name in ((10, "reference.bit"), (14, "ddr14.bit"))}
    frames = {width: read_stream(openxc7, part, path) for width, path in streams.items()}
    for width, image in frames.items():
        check_width(f"{profile} width {width}", image, assignments[width])
    if changes(frames[10], frames[14]) != delta:
        raise ValueError(f"The complete signed frame delta differs from the prediction for {profile}")
    return {"checkpoint_sha256": digest(run / "reference.dcp"), "effective_settings_sha256": digest(run / "effective.tsv"),
            "bitstreams_sha256": {width: digest(path) for width, path in streams.items()},
            "route_status": routes[0], "positions": len(delta), "controlled_frame_masks": compact_masks(delta)}


def verify_open(run, builds, encoders, openxc7, part, profile, assignments, delta):
    _, _, tile, master_site, slave_site = PROFILES[profile]
    evidence = json.loads((run / "width-verification.json").read_text())
    if (evidence["status"] != "controlled-iserdes-width-expansion-verified" or evidence["profile"] != profile
            or evidence["signed_frame_delta"] != to_absolute(delta)):
        raise ValueError("The native reference did not verify this pair and width transition")
    frames = {}
    result = {}
    for width, build, encoder, native_file in zip((10, 14), builds, encoders, ("reference.bit", "ddr14.bit"), strict=True):
        if any((build / name).read_text() != content for name, content in open_inputs(profile, width).items()):
            raise ValueError(f"The open width-{width} build used a different fixture")
        module, = json.loads((build / "routed.json").read_text())["modules"].values()
        master, slave = (module["cells"][role] for role in ("master", "slave"))
        for cell, role, site in ((master, "MASTER", master_site), (slave, "SLAVE", slave_site)):
            if (cell["type"] != "ISERDESE2_ISERDESE2" or cell["attributes"]["NEXTPNR_BEL"] != f"{site}/ISERDESE2"
                    or cell["parameters"]["SERDES_MODE"] != role or int(cell["parameters"]["DATA_WIDTH"], 2) != width):
                raise ValueError(f"The open width-{width} build placed an unexpected {role} cell")
        for index in (1, 2):
            net = module["netnames"][f"shift{index}"]
            kind = tile[:4]
            link = f"{tile}/{kind}_ISOUT{index}0->{tile}/{kind}_ISIN{index}1"
            if (net["bits"] != master["connections"][f"SHIFTOUT{index}"]
                    or net["bits"] != slave["connections"][f"SHIFTIN{index}"]
                    or link not in net["attributes"]["ROUTING"].split(";")):
                raise ValueError(f"The open width-{width} build is missing physical cascade link {index}")
        opened = frames[width] = read_stream(openxc7, part, build / "design.bit")
        check_width(f"open {profile} width {width}", opened, assignments[width])
        native = run / native_file
        if digest(native) != evidence["bitstreams_sha256"][str(width)]:
            raise ValueError(f"The Vivado width-{width} reference changed")
        bitstream = digest(build / "design.bit")
        ledger = json.loads((build / "build-ledger.json").read_text())
        hashes = {Path(name.strip()).name: value for value, name in
                  (line.split(maxsplit=1) for line in (encoder / "artifacts.sha256").read_text().splitlines())}
        payload = digest(encoder / "project.bin")
        if (ledger["artifacts_sha256"]["design.bit"] != bitstream
                or hashes["feature-ledger.tsv"] != digest(build / "feature-ledger.tsv")
                or payload != hashes["project.bin"] or payload != hashes["reference.bin"]
                or payload != digest(encoder / "reference.bin")):
            raise ValueError(f"The width-{width} Rust payload disagrees with the open build")
        native_image = read_stream(openxc7, part, native)
        result[width] = {"positions_checked": len(assignments[width]), "decoded_positions_different_from_vivado": len(opened ^ native_image),
                         "configuration": to_absolute({coord: int(value) for coord, value in assignments[width].items()}),
                         "routed_design_sha256": digest(build / "routed.json"), "open_bitstream_sha256": bitstream,
                         "open_fasm_sha256": digest(build / "design.fasm"), "rust_payload_sha256": payload}
    if changes(frames[10], frames[14]) != delta:
        raise ValueError("The open width transition disagrees with the complete predicted frame delta")
    report = {**TOOL, "status": "verified-open-iserdes-width-expansion", "profile": profile,
              "native_evidence_sha256": digest(run / "width-verification.json"), "hardware": "pending",
              "complete_open_width_transition": to_absolute(delta), "cases": result}
    (run / "open-width-verification.json").write_text(json_text(report))
    print(f"Verified the routed ISERDES fields, full width transition and Rust payloads for {profile}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "predict", "verify", "prepare-open", "verify-open"))
    parser.add_argument("run", type=Path)
    parser.add_argument("profile", choices=PROFILES)
    parser.add_argument("--open-builds", nargs=2, type=Path, metavar=("WIDTH10", "WIDTH14"))
    parser.add_argument("--encoder-runs", nargs=2, type=Path, metavar=("WIDTH10", "WIDTH14"))
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if args.phase == "prepare-open":
        args.run.mkdir()
        for width in (10, 14):
            write_files(args.run / f"width{width}", open_inputs(args.profile, width))
        return
    expected = inputs(args.profile)
    if args.phase == "prepare":
        write_files(args.run, expected)
        return
    if any((args.run / name).read_text() != content for name, content in expected.items()):
        raise ValueError("The test fixture differs from the generated ISERDES inputs")
    positive, negative, tile, *_ = PROFILES[args.profile]
    database = xc7target.database(args.openxc7)
    part = database / PART / "part.yaml"
    grid = Database(str(database), PART).grid()
    assignments = {width: assigned_fields(grid, tile, width) for width in (10, 14)}
    if assignments[10].keys() != assignments[14].keys():
        raise ValueError("Expected both widths to use the same named device fields")
    delta = {coord: int(value) for coord, value in assignments[14].items() if assignments[10][coord] != value}
    plan = {**TOOL, "scope": "Cascaded ISERDESE2 MASTER and SLAVE networking DDR widths and their MMCM divider",
            "profile": args.profile, "tile": tile, "package_pins": [positive, negative],
            "input_sha256": {name: digest(args.run / name) for name in expected},
            "named_fields": len(assignments[10]), "signed_frame_delta": to_absolute(delta)}
    prediction = args.run / "width-plan.json"
    if args.phase == "predict":
        with prediction.open("x") as output:
            output.write(json_text(plan))
        return
    if json.loads(prediction.read_text()) != plan:
        raise ValueError("The saved width predictions differ from the named configuration fields")
    if args.phase == "verify-open":
        if args.open_builds is None or args.encoder_runs is None:
            parser.error("verify-open requires both open build and encoder directories in width order")
        verify_open(args.run, args.open_builds, args.encoder_runs, args.openxc7, part, args.profile, assignments, delta)
        return
    result = verify(args.run, args.openxc7, part, args.profile, assignments, delta)
    record = {**plan, **result, "prediction_sha256": digest(prediction),
              "status": "controlled-iserdes-width-expansion-verified"}
    (args.run / "width-verification.json").write_text(json_text(record))
    print(f"Verified {plan['named_fields']} named fields and {len(delta)} complete changes on {positive}/{negative}")


if __name__ == "__main__":
    main()
