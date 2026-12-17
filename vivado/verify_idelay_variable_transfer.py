#!/usr/bin/env python3
"""Transfer the measured IDELAY mode settings to four Basys 3 I/O tile types."""

import argparse
import csv
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import coordinate, position, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, checked_bits, json_text, read_stream
from verify_idelay_variable_modes import DEFAULTS, PROPERTIES
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


PINS = ("V17", "V16", "V19", "U19", "T3", "R3", "U1", "T1")
SITES = ("IDELAY_X0Y11", "IDELAY_X0Y12", "IDELAY_X0Y19", "IDELAY_X0Y20",
         "IDELAY_X1Y45", "IDELAY_X1Y46", "IDELAY_X1Y43", "IDELAY_X1Y44")
SETTINGS = {
    "base": (DEFAULTS,) * len(SITES),
    "mix_a": (("VAR_LOAD", "FALSE", "TRUE", "TRUE", "CLOCK"), ("VARIABLE", "FALSE", "FALSE", "FALSE", "DATA"),
              ("VAR_LOAD_PIPE", "FALSE", "FALSE", "TRUE", "CLOCK"), ("VAR_LOAD", "TRUE", "TRUE", "FALSE", "DATA"),
              ("VARIABLE", "FALSE", "TRUE", "TRUE", "CLOCK"), DEFAULTS,
              ("VAR_LOAD", "TRUE", "FALSE", "FALSE", "CLOCK"), ("VAR_LOAD_PIPE", "FALSE", "TRUE", "TRUE", "DATA")),
    "mix_b": (("VARIABLE", "FALSE", "TRUE", "FALSE", "DATA"), ("VAR_LOAD_PIPE", "FALSE", "TRUE", "TRUE", "CLOCK"),
              ("VAR_LOAD", "FALSE", "TRUE", "TRUE", "CLOCK"), ("VARIABLE", "FALSE", "FALSE", "FALSE", "DATA"),
              ("VAR_LOAD", "TRUE", "FALSE", "FALSE", "CLOCK"), ("VAR_LOAD_PIPE", "FALSE", "TRUE", "TRUE", "DATA"),
              ("VAR_LOAD_PIPE", "FALSE", "FALSE", "TRUE", "CLOCK"), ("VAR_LOAD", "TRUE", "TRUE", "FALSE", "DATA")),
}
ORDINARY = {"ordinary_all": (("VAR_LOAD", "FALSE", *DEFAULTS[2:]),) * len(SITES)}
BLOCK = BlockType.CLB_IO_CLK


def case_table(settings):
    rows = [("case", "site", *PROPERTIES)]
    rows.extend((case, site, *values) for case, cells in settings.items() for site, values in zip(SITES, cells, strict=True))
    return "".join("\t".join(row) + "\n" for row in rows)


def fixture_files():
    fixture = Path(__file__).parent
    source = (fixture / "idelay_variable_probe.v").read_text()
    replacements = {
        "    input wire switch0,\n    input wire switch1,": "    input wire [7:0] switches,",
        "wire [1:0] direct, delayed_data;": "wire [7:0] direct, delayed_data;",
        "wire [4:0] observed_taps [1:0];": "wire [39:0] observed_taps;",
        "    IBUF data_buffer0 (.I(switch0), .O(direct[0]));\n    IBUF data_buffer1 (.I(switch1), .O(direct[1]));\n": "",
        "index < 2": "index < 8",
        "begin : delays\n": "begin : delays\n        IBUF data_buffer (.I(switches[index]), .O(direct[index]));\n",
        ".CINVCTRL(taps[index])": ".CINVCTRL(taps[index % 5])",
        "observed_taps[index]": "observed_taps[index * 5 +: 5]",
        "observed_taps[0], observed_taps[1]": "observed_taps",
    }
    for old, new in replacements.items():
        if source.count(old) != 1:
            raise ValueError(f"The IDELAY fixture no longer has the expected {old!r}")
        source = source.replace(old, new)
    xdc = [line for line in (fixture / "basys3.xdc").read_text().splitlines() if "get_ports switch" not in line]
    xdc.extend(f"set_property -dict {{PACKAGE_PIN {pin} IOSTANDARD LVCMOS33}} [get_ports {{switches[{index}]}}]"
               for index, pin in enumerate(PINS))
    return {"probe.v": source, "pins.xdc": "\n".join(xdc) + "\n",
            "controls.tsv": case_table(SETTINGS)}


def transfer_plan(args, database, pins_path, settings):
    model = json.loads(args.model.read_text())
    if model["status"] != "controlled-idelay-variable-modes-verified" or model["part"] != PART:
        raise ValueError("The transfer requires the verified two-site IDELAY calibration")
    grid = database.grid()
    source = grid.gridinfo_at_tilename(model["tile"]).bits[BLOCK]
    source_deltas = model["one_factor_frame_changes"]
    local = {name: {coordinate(pos): value for pos, value in fields.items()}
             for name, fields in source_deltas.items()}
    local["mode_type"] = {coord: value for coord, value in local["variable"].items()
                          if coord not in local["ordinary_load"]}
    tiles = {site: tile for tile in grid.tiles() for site in grid.gridinfo_at_tilename(tile).sites if site in SITES}
    with pins_path.open() as stream:
        package = {row["pin"]: row["site"].replace("IOB_", "IDELAY_")
                   for row in csv.DictReader(stream)}
    if [package[pin] for pin in PINS] != list(SITES) or len(set(tiles.values())) != 4:
        raise ValueError("The package pin and tile assignments differ from the declared transfer sites")

    expected = {}
    for case, cells in settings.items():
        delta = {}
        for index, (site, (mode, pipe, cinv, performance, signal)) in enumerate(zip(SITES, cells, strict=True)):
            target = grid.gridinfo_at_tilename(tiles[site]).bits[BLOCK]
            controls = (("mode_type", mode == "VARIABLE"), ("ordinary_load", pipe == "FALSE"),
                        ("no_cinv", cinv == "FALSE"), ("performance", performance == "TRUE"),
                        ("clock_signal", signal == "CLOCK"))
            for name, active in controls:
                if active:
                    for (frame, word, bit), value in local[name].items():
                        offset = word - source.offset
                        if offset // 2 == index % 2:
                            addr = target.base_address + int(frame, 16) - source.base_address
                            delta[(f"{addr:08x}", target.offset + offset, bit)] = value
        expected[case] = to_absolute(delta)
    return {"part": PART, "basis_sha256": digest(args.model), "source_sha256": digest(args.run / "probe.v"),
            "constraints_sha256": digest(args.run / "pins.xdc"),
            "sites": {site: {"pin": pin, "tile": tiles[site]} for site, pin in zip(SITES, PINS, strict=True)},
            "complete_frame_changes": expected}


def verify_aliases(database, plan, images):
    grid = database.grid()
    aliases = {}
    for index, site in enumerate(SITES):
        tile = plan["sites"][site]["tile"]
        info = grid.gridinfo_at_tilename(tile)
        name = f"{info.tile_type}.IDELAY_Y{1 - index % 2}.IDELAY_TYPE_VAR_LOAD"
        mapper = grid.get_tile_segbits_at_tilename(tile)
        original = database.get_tile_segbits(info.tile_type).segbits[BLOCK][name]
        scope = {(f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32): bit.isset
                 for _, bit in mapper.feature_to_bits(info.bits, name)}
        covered_modes = set()
        for case, image in images.items():
            mode = (SETTINGS | ORDINARY)[case][index][0]
            if mode in {"VAR_LOAD_PIPE", "VAR_LOAD"}:
                checked_bits(image, scope, name + " in " + mode)
                covered_modes.add(mode)
        if covered_modes != {"VAR_LOAD_PIPE", "VAR_LOAD"}:
            raise ValueError(f"Missing independent VAR_LOAD and VAR_LOAD_PIPE evidence at {site}")
        aliases[f"{name}_PIPE"] = {
            "equivalent_type_feature": name,
            "signed_type_bits": [f"{'' if bit.isset else '!'}{bit.word_column:02d}_{bit.word_bit:02d}" for bit in original],
        }
    return aliases


def verify_open(args, part):
    proof = args.run / "transfer-verification.json"
    record = json.loads(proof.read_text())
    reference, bitstream = args.run / "base.bit", args.build / "design.bit"
    if (record["status"] != "controlled-idelay-variable-modes-transferred"
            or record["bitstreams_sha256"]["base"] != digest(reference)
            or record["part_yaml_sha256"] != digest(part)):
        raise ValueError("The baseline and verified IDELAY transfer data differ")
    native = read_stream(args.openxc7, part, reference)
    actual = read_stream(args.openxc7, part, bitstream)
    scope = {coordinate(coord) for delta in record["complete_frame_changes"].values() for coord in delta}
    expected = {coord: int(coord in native) for coord in scope}
    checked_bits(actual, expected, "The OpenXC7 IDELAY transfer")
    manifest = args.build / "idelay-artix7/overlay.json"
    overlay = json.loads(manifest.read_text())
    if overlay["transfer_sha256"] != digest(proof) or len(overlay["tables_sha256"]) != 4:
        raise ValueError("The open assembly used different IDELAY tile definitions")
    payload = args.encoder / "project.bin"
    if digest(payload) != digest(args.encoder / "reference.bin"):
        raise ValueError("OpenXC7 and Rust assembled different payloads")
    ledger = args.build / "feature-ledger.tsv"
    artifacts = {Path(path).name: sha for sha, path in
                 (line.split(maxsplit=1) for line in (args.encoder / "artifacts.sha256").read_text().splitlines())}
    if artifacts["feature-ledger.tsv"] != digest(ledger) or artifacts["project.bin"] != digest(payload):
        raise ValueError("The Rust artifact does not match the current open build")
    report = {
        **TOOL, "hardware": "pending", "status": "absolute-idelay-fields-and-rust-payload-matched",
        "transfer_sha256": digest(proof), "vivado_bitstream_sha256": digest(reference),
        "open_bitstream_sha256": digest(bitstream), "feature_ledger_sha256": digest(ledger),
        "rust_payload_sha256": digest(payload), "overlay_manifest_sha256": digest(manifest),
        "positions_checked": len(scope), "absolute_field_values": to_absolute(expected),
        "source_sha256": digest(args.build / "source.v"), "constraints_sha256": digest(args.build / "constraints.xdc"),
    }
    (args.build / "idelay-transfer-assembly.json").write_text(json_text(report))
    print(f"OpenXC7 matched {len(scope)} Vivado IDELAY positions across four tile types")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "predict", "predict-load", "verify", "verify-open"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--build", type=Path)
    parser.add_argument("--encoder", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    files = fixture_files()
    if args.phase == "prepare":
        args.run.mkdir()
        for name, contents in files.items():
            (args.run / name).write_text(contents)
        (args.run / "ordinary").mkdir()
        (args.run / "ordinary" / "controls.tsv").write_text(case_table(ORDINARY))
        return
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    if args.phase == "verify-open":
        if args.build is None or args.encoder is None:
            parser.error("The OpenXC7 comparison requires --build and --encoder")
        verify_open(args, part)
        return
    if args.model is None:
        parser.error("--model is required to predict or verify the transfer")
    for name, contents in files.items():
        if (args.run / name).read_text() != contents:
            raise ValueError(f"The reproduced fixture differs at {name}")
    database = Database(str(root), PART)
    pins = part.with_name("package_pins.csv")
    plan = transfer_plan(args, database, pins, SETTINGS)
    plan["settings_sha256"] = digest(args.run / "controls.tsv")
    prediction = args.run / "predictions.json"
    if args.phase == "predict":
        with prediction.open("x") as stream:
            stream.write(json_text(plan))
        return
    ordinary = args.run / "ordinary"
    if (ordinary / "controls.tsv").read_text() != case_table(ORDINARY):
        raise ValueError("The ordinary-load controls differ from the transfer fixture")
    load_plan = transfer_plan(args, database, pins, ORDINARY)
    load_plan["settings_sha256"] = digest(ordinary / "controls.tsv")
    load_prediction = ordinary / "predictions.json"
    if args.phase == "predict-load":
        with load_prediction.open("x") as stream:
            stream.write(json_text(load_plan))
        return
    if plan != json.loads(prediction.read_text()) or (args.run / "settings.tsv").read_text() != files["controls.tsv"]:
        raise ValueError("The prediction or effective IDELAY transfer settings changed")
    if (load_plan != json.loads(load_prediction.read_text())
            or (ordinary / "settings.tsv").read_text() != case_table(ORDINARY)):
        raise ValueError("The prediction or effective ordinary-load settings changed")
    paths = {case: args.run / f"{case}.bit" for case in SETTINGS}
    paths.update({case: ordinary / f"{case}.bit" for case in ORDINARY})
    images = {case: read_stream(args.openxc7, part, path) for case, path in paths.items()}
    base = images["base"]
    if base != read_stream(args.openxc7, part, args.run / "reference.bit"):
        raise ValueError("The transfer baseline differs from the routed reference")
    mask = set()
    frame_changes = plan["complete_frame_changes"] | load_plan["complete_frame_changes"]
    for case, bits in images.items():
        delta = changes(base, bits)
        if to_absolute(delta) != frame_changes[case]:
            raise ValueError(f"The complete IDELAY transfer frame change differs in {case}")
        mask.update(delta)
    record = {**TOOL, **plan, "status": "controlled-idelay-variable-modes-transferred",
              "part_yaml_sha256": digest(part), "checkpoint_sha256": digest(args.run / "reference.dcp"),
              "prediction_sha256": digest(prediction), "positions": len(mask), "controlled_frame_masks": compact_masks(mask),
              "ordinary_load_prediction_sha256": digest(load_prediction), "complete_frame_changes": frame_changes,
              "route_counts": route_counts(args.run / "route-status.rpt"),
              "pipeline_type_aliases": verify_aliases(database, plan, images),
              "bitstreams_sha256": {case: digest(path) for case, path in paths.items()},
              "verification": "exact-decoded-frame-data-match"}
    (args.run / "transfer-verification.json").write_text(json_text(record))
    print(f"Verified three delay cases at {len(mask)} frame positions across four tile types")


if __name__ == "__main__":
    main()
