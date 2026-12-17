#!/usr/bin/env python3
"""Verify ISERDESE2 initial states, reset values, input inversion and CE count."""

import argparse
import json
from pathlib import Path

from prjxray.db import Database

from compare_fasm_replay import route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, checked_bits, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_io_iserdes_width import TILES, open_fixture, width_fields
from verify_ram_reference import compact_masks
import xc7target


PROPERTIES = tuple(f"{mode}_Q{index}" for mode in ("INIT", "SRVAL") for index in range(1, 5)) + (
    "NUM_CE", "IS_D_INVERTED")
DEFAULTS = (0,) * 8 + (2, 0)
PILOT = {
    "base": (DEFAULTS, DEFAULTS),
    "reset_values": ((1, 0, 1, 0, 0, 0, 1, 1, 1, 1), (0, 1, 0, 1, 1, 1, 0, 0, 2, 0)),
    "startup_values": ((0, 1, 0, 1, 1, 0, 1, 0, 2, 0), (1, 0, 1, 0, 0, 1, 0, 1, 1, 1)),
    "alternate": ((1, 1, 0, 0, 0, 1, 1, 0, 1, 0), (1, 0, 0, 1, 1, 0, 0, 1, 1, 1)),
}
HELDOUT = {
    "base": (DEFAULTS, DEFAULTS),
    "mix_one": ((1, 1, 1, 0, 1, 0, 0, 1, 1, 0), (0, 1, 1, 1, 0, 1, 1, 0, 2, 1)),
    "mix_two": ((0, 0, 0, 1, 0, 1, 1, 0, 2, 1), (1, 0, 0, 0, 1, 0, 0, 1, 1, 0)),
}


def inputs(grid, tile, cases):
    info = grid.gridinfo_at_tilename(tile)
    sites = sorted(site for site, kind in info.sites.items() if kind == "ILOGICE3")
    rows = [("case", "site", *PROPERTIES)]
    rows.extend((case, site, *map(str, values)) for case, cells in cases.items()
                for site, values in zip(sites, cells, strict=True))
    return sites, "".join("\t".join(row) + "\n" for row in rows)


def states(grid, tile, cases):
    sites, _ = inputs(grid, tile, cases)
    info = grid.gridinfo_at_tilename(tile)
    mapper = grid.get_tile_segbits_at_tilename(tile)
    result = {}
    for case, cells in cases.items():
        result[case] = fields = {}
        for site, values in zip(sites, cells, strict=True):
            half = int(site.rsplit("Y", 1)[1]) % 2
            prefix = f"{info.tile_type}.ILOGIC_Y{half}"
            settings = {f"IFF.Z{name}": not value for name, value in zip(PROPERTIES[:8], values[:8], strict=True)}
            settings[f"ISERDES.NUM_CE.N{values[8]}"] = True
            settings["ZINV_D"] = not values[9]
            for feature, enabled in settings.items():
                for _, bit in mapper.feature_to_bits(info.bits, f"{prefix}.{feature}"):
                    coord = f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32
                    if coord in fields:
                        raise ValueError(f"Serializer state fields overlap at {coord}")
                    fields[coord] = int(enabled == bit.isset)
    return result


def expected_changes(image, cases):
    checked_bits(image, cases["base"], "The DDR4 serializer baseline")
    return {case: {coord: value for coord, value in fields.items() if (coord in image) != bool(value)}
            for case, fields in cases.items()}


def verify_run(args, part, directory, matrix, base, expected):
    if (directory / "settings.tsv").read_text() != matrix:
        raise ValueError(f"The effective serializer states differ in {directory}")
    digests = {}
    for case, delta in expected.items():
        path = directory / f"{case}.bit"
        actual = changes(base, read_stream(args.openxc7, part, path))
        if actual != delta:
            raise ValueError(f"{case} differs at {len(actual.items() ^ delta.items())} signed frame positions")
        digests[case] = digest(path)
    return digests


def open_probe(case):
    source, pins = open_fixture("DDR", 4, direct=True)
    first, second = reversed(PILOT[case])
    fields = []
    for prop, a, b in zip(PROPERTIES, first, second, strict=True):
        radix = "" if prop == "NUM_CE" else "1'b"
        fields.append(f".{prop}(index == 0 ? {radix}{a} : {radix}{b})")
    return source.replace(".NUM_CE(2)", ",\n            ".join(fields)), pins


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "predict", "verify", "prepare-open", "verify-open"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--calibration", type=Path)
    parser.add_argument("--width-run", type=Path)
    parser.add_argument("--case", choices=("reset_values", "startup_values"))
    parser.add_argument("--build", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    grid = Database(str(root), PART).grid()
    sites, pilot = inputs(grid, TILES["calibration"], PILOT)
    _, heldout = inputs(grid, TILES["transfer"], HELDOUT)
    if args.phase == "prepare":
        args.run.mkdir()
        for scope, matrix in (("calibration", pilot), ("heldout", heldout)):
            directory = args.run / scope
            directory.mkdir()
            (directory / "controls.tsv").write_text(matrix)
        return
    if args.phase.endswith("-open"):
        if args.case is None:
            parser.error("OpenXC7 verification requires --case")
        source, pins = open_probe(args.case)
        if args.phase == "prepare-open":
            args.run.mkdir()
            (args.run / "probe.v").write_text(source)
            (args.run / "pins.xdc").write_text(pins)
            return
        if args.build is None or args.calibration is None:
            parser.error("verify-open requires --build and --calibration")
        verify_open(args, part, grid, sites, source, pins)
        return
    if args.calibration is None or args.width_run is None:
        parser.error("Native prediction and verification require --calibration and --width-run")
    if (args.calibration / "controls.tsv").read_text() != pilot or (args.run / "controls.tsv").read_text() != heldout:
        raise ValueError("The prospective serializer settings changed")
    prior = args.width_run
    width_record = prior / "verification.json"
    width_proof = json.loads(width_record.read_text())
    pilot_ref, held_ref = (prior / scope / "ddr4.bit" for scope in ("calibration", "transfer"))
    if (width_proof["status"] != "controlled-iserdes-width-transferred" or width_proof["data_rate"] != "DDR"
            or width_proof["calibration"]["bitstreams_sha256"]["ddr4"] != digest(pilot_ref)
            or width_proof["verification"]["bitstreams_sha256"]["ddr4"] != digest(held_ref)):
        raise ValueError("Expected the independently verified DDR4 serializer reference at both pin pairs")
    base = read_stream(args.openxc7, part, pilot_ref)
    transfer_base = read_stream(args.openxc7, part, held_ref)
    modeled = expected_changes(base, states(grid, TILES["calibration"], PILOT))
    verified = verify_run(args, part, args.calibration, pilot, base, modeled)
    expected = expected_changes(transfer_base, states(grid, TILES["transfer"], HELDOUT))
    plan = {
        "part": PART, "tile": TILES["transfer"], "settings_sha256": digest(args.run / "controls.tsv"),
        "checkpoint_sha256": digest(prior / "transfer" / "reference.dcp"),
        "calibration_bitstreams_sha256": verified,
        "exact_calibration_signed_changes": {case: to_absolute(values) for case, values in modeled.items()},
        "heldout_signed_changes": {case: to_absolute(values) for case, values in expected.items()},
    }
    prediction = args.run / "predictions.json"
    if args.phase == "predict":
        with prediction.open("x") as f:
            f.write(json_text(plan))
        return
    if plan != json.loads(prediction.read_text()):
        raise ValueError("The saved serializer state transfer prediction changed")
    result = verify_run(args, part, args.run, heldout, transfer_base, expected)
    mask = {coord for delta in (*modeled.values(), *expected.values()) for coord in delta}
    summary = {
        **TOOL, **plan, "status": "controlled-iserdes-states-verified",
        "width_record_sha256": digest(width_record), "prediction_sha256": digest(prediction),
        "part_yaml_sha256": digest(part), "heldout_bitstreams_sha256": result, "positions": len(mask),
        "controlled_frame_masks": compact_masks(mask), "reference_route_counts": route_counts(prior / "transfer" / "route-status.rpt"),
        "verification": "exact-decoded-frame-data-match",
    }
    (args.run / "verification.json").write_text(json_text(summary))
    print(f"Verified two serializer state mixtures at a second pair of pins and {len(mask)} changed positions")


def verify_open(args, part, grid, sites, source, pins):
    record_path = args.run / "verification.json"
    record = json.loads(record_path.read_text())
    native_path = args.calibration / f"{args.case}.bit"
    build = args.build
    if (record["status"] != "controlled-iserdes-states-verified"
            or record["calibration_bitstreams_sha256"][args.case] != digest(native_path)
            or (build / "source.v").read_text() != source or (build / "constraints.xdc").read_text() != pins):
        raise ValueError("The open or native builds differ from the verified state experiment")
    module, = json.loads((build / "routed.json").read_text())["modules"].values()
    receivers = [cell for cell in module["cells"].values() if cell["type"] == "ISERDESE2_ISERDESE2"]
    actual_sites = {cell["attributes"]["NEXTPNR_BEL"].split("/", 1)[0] for cell in receivers}
    if actual_sites != set(sites) or len(receivers) != len(sites) or any(
        cell["parameters"]["DATA_RATE"] != "DDR" or int(cell["parameters"]["DATA_WIDTH"], 2) != 4
        or cell["parameters"]["IOBDELAY"] != "NONE" for cell in receivers
    ):
        raise ValueError("The serializer state build used different sites, width, or input mode")
    fields = states(grid, TILES["calibration"], PILOT)[args.case]
    bitstream = build / "design.bit"
    for path in (native_path, bitstream):
        frame = read_stream(args.openxc7, part, path)
        checked_bits(frame, fields, path.name)
        checked_bits(frame, width_fields(grid, TILES["calibration"], "DDR", 4), path.name)
    for payload in build.glob("encoder.*/project.bin"):
        if (payload.parent / "artifacts.sha256").is_file() and digest(payload) == digest(payload.with_name("reference.bin")):
            break
    else:
        raise ValueError("Missing byte-exact Rust assembly for the open serializer state build")
    print(json_text({
        **TOOL, "status": "absolute-iserdes-state-fields-match", "hardware": "pending",
        "state_model_sha256": digest(record_path), "case": args.case, "positions_checked": len(fields),
        "absolute_field_values": to_absolute(fields), "open_bitstream_sha256": digest(bitstream),
        "vivado_bitstream_sha256": digest(native_path), "encoder_payload_sha256": digest(payload),
        "feature_ledger_sha256": digest(build / "feature-ledger.tsv"), "source_sha256": digest(build / "source.v"),
    }), end="")


if __name__ == "__main__":
    main()
