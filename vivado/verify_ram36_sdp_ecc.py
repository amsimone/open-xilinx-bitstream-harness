#!/usr/bin/env python3
"""Control and verify read and write ECC in 72-bit simple-dual-port RAMB36E1."""

import argparse
import csv
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import position, route_counts
from lut_bank import PART, digest
from ram36_output_bank import selected_sites, site_inventory
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


FIELDS = ("EN_ECC_READ", "EN_ECC_WRITE")
BASE = ("FALSE", "FALSE")
READ = ("TRUE", "FALSE")
WRITE = ("FALSE", "TRUE")
BOTH = ("TRUE", "TRUE")


def source_text(settings):
    units = [f"""module ram36_sdp_ecc_probe(input wire clk, input wire switch0, input wire switch1, output wire led);
    reg [8:0] address = 0;
    always @(posedge clk) address <= address + 1'b1;
    wire [{len(settings) - 1}:0] sense;
    assign led = ^sense;
"""]
    for index, (site, (ecc_read, ecc_write)) in enumerate(settings.items()):
        units.append(f"""    wire [31:0] lo_{index}, hi_{index};
    (* DONT_TOUCH = "TRUE", LOC = "{site}" *)
    RAMB36E1 #(
        .RAM_MODE("SDP"), .READ_WIDTH_A(72), .WRITE_WIDTH_A(0),
        .READ_WIDTH_B(0), .WRITE_WIDTH_B(72), .DOA_REG(0), .DOB_REG(0),
        .WRITE_MODE_A("READ_FIRST"), .WRITE_MODE_B("READ_FIRST"),
        .EN_ECC_READ("{ecc_read}"), .EN_ECC_WRITE("{ecc_write}")
    ) ram_{index} (
        .CLKARDCLK(clk), .CLKBWRCLK(clk), .ENARDEN(1'b1), .ENBWREN(switch1),
        .ADDRARDADDR({{1'b1, address, 6'b0}}),
        .ADDRBWRADDR({{1'b1, ~address[8], address[7:0], 6'b0}}),
        .DIADI({{16{{address[0], switch0}}}}), .DIBDI({{16{{address[1], switch1}}}}),
        .DIPADIP(4'b0), .DIPBDIP(4'b0), .WEA(4'b0), .WEBWE(8'hff),
        .RSTRAMARSTRAM(1'b0), .RSTRAMB(1'b0),
        .RSTREGARSTREG(1'b0), .RSTREGB(1'b0), .REGCEAREGCE(1'b1), .REGCEB(1'b0),
        .CASCADEINA(1'b0), .CASCADEINB(1'b0), .INJECTDBITERR(1'b0), .INJECTSBITERR(1'b0),
        .DOADO(lo_{index}), .DOBDO(hi_{index})
    );
    assign sense[{index}] = ^{{lo_{index}, hi_{index}}};
""")
    return "".join([*units, "endmodule\n"])


def matrix_rows(cases):
    return [("case", "site", *FIELDS), *((case, site, *values)
            for case, settings in cases.items() for site, values in settings.items())]


def check_matrix(path, expected):
    with path.open() as source:
        actual = [tuple(row) for row in csv.reader(source, delimiter="\t")]
    if actual != matrix_rows(expected):
        raise ValueError(f"Unexpected RAM ECC settings in {path}")


def xray_fields(database, sites):
    assignments = {}
    for site, (kind, window) in sites.items():
        mapper = database.get_tile_segbits(kind)
        for field in FIELDS:
            (_, bit), = mapper.feature_to_bits({BlockType.CLB_IO_CLK: window}, f"{kind}.RAMB36.{field}")
            if not bit.isset:
                raise ValueError(f"Unexpected Project X-Ray polarity at {site}.{field}")
            assignments[site, field] = f"{bit.word_column:08x}", bit.word_bit // 32, bit.word_bit % 32
    if len(assignments) != len(set(assignments.values())):
        raise ValueError("Independent RAM ECC controls share a coordinate")
    return assignments


def expected_changes(settings, assignments):
    return {assignments[site, field]: 1 for site, values in settings.items()
            for field, enabled in zip(FIELDS, values) if enabled == "TRUE"}


def verify_open(run, build, case, settings, assignments, openxc7, part):
    with (build / "routed.json").open() as source:
        module, = json.load(source)["modules"].values()
    actual = {cell["attributes"]["NEXTPNR_BEL"].split("/", 1)[0]: tuple(cell["parameters"][field] for field in FIELDS)
              for cell in module["cells"].values() if cell["type"] == "RAMB36E1_RAMB36E1"}
    if actual != settings or (build / "source.v").read_text() != source_text(settings):
        raise ValueError("The open RAMB36 ECC fixture uses different sites or settings")
    record = run / "verification.json"
    model = json.loads(record.read_text())
    reference = run / "heldout" / f"{case}.bit"
    if (model["status"] != "controlled-ram36-sdp-ecc-verified" or model["part_yaml_sha256"] != digest(part)
            or model["held_out_bitstreams_sha256"][case] != digest(reference)):
        raise ValueError("Expected the verified RAMB36 ECC reference")
    scope = set(assignments.values())
    expected = read_stream(openxc7, part, reference) & scope
    bitstream = build / "design.bit"
    observed = read_stream(openxc7, part, bitstream) & scope
    if expected != set(expected_changes(settings, assignments)) or observed != expected:
        raise ValueError(f"The assembled RAMB36 ECC controls differ in {case}")
    for payload in build.glob("encoder.*/project.bin"):
        if (payload.parent / "artifacts.sha256").is_file() and digest(payload) == digest(payload.with_name("reference.bin")):
            break
    else:
        raise ValueError("Missing byte-exact Rust assembly for this RAMB36 ECC build")
    result = {**TOOL, "status": "absolute-ram36-sdp-ecc-fields-match", "case": case, "positions_checked": len(scope),
              "configuration": to_absolute({coord: int(coord in observed) for coord in scope}),
              "model_sha256": digest(record), "vivado_bitstream_sha256": digest(reference),
              "open_bitstream_sha256": digest(bitstream), "project_encoder_payload_sha256": digest(payload),
              "routed_sha256": digest(build / "routed.json"), "feature_ledger_sha256": digest(build / "feature-ledger.tsv"),
              "source_sha256": digest(build / "source.v"), "constraints_sha256": digest(build / "constraints.xdc")}
    print(json_text(result), end="")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "predict", "verify", "prepare-open", "verify-open"))
    parser.add_argument("inventory", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--case", choices=("both_left", "both_right"))
    parser.add_argument("--build", type=Path)
    args = parser.parse_args()
    if args.phase.endswith("-open") and not args.case:
        parser.error("Open assembly requires a held-out case")
    if args.phase == "verify-open" and args.build is None:
        parser.error("verify-open requires an OpenXC7 build directory")
    db = xc7target.database(args.openxc7)
    part = db / PART / "part.yaml"
    database = Database(str(db), PART)
    sites = selected_sites(site_inventory(args.inventory, database), None)
    left, right = sites
    controls = {"no_ecc": dict.fromkeys(sites, BASE), "ecc_read": dict.fromkeys(sites, READ),
                "ecc_write": dict.fromkeys(sites, WRITE)}
    heldouts = {"both_left": {left: BOTH, right: WRITE}, "both_right": {left: READ, right: BOTH}}
    run = args.run
    if args.phase == "prepare-open":
        run.mkdir()
        (run / "probe.v").write_text(source_text(heldouts[args.case]))
        constraints = Path(__file__).with_name("basys3.xdc").read_text()
        placements = "".join(f"set_property BEL {site}/RAMB36E1 [get_cells ram_{index}]\n"
                             for index, site in enumerate(sites))
        (run / "pins.xdc").write_text(constraints + placements)
        return
    if args.phase == "verify-open":
        verify_open(run, args.build, args.case, heldouts[args.case], xray_fields(database, sites), args.openxc7, part)
        return
    if args.phase == "prepare":
        run.mkdir()
        (run / "probe.v").write_text(source_text(controls["no_ecc"]))
        for name, cases in (("controls", controls), ("heldouts", heldouts)):
            with (run / f"{name}.tsv").open("x", newline="") as output:
                csv.writer(output, delimiter="\t", lineterminator="\n").writerows(matrix_rows(cases))
        return

    if (run / "probe.v").read_text() != source_text(controls["no_ecc"]):
        raise ValueError("The RAM ECC source differs from the fixed 72-bit SDP fixture")
    check_matrix(run / "controls.tsv", controls)
    check_matrix(run / "settings.tsv", controls)
    check_matrix(run / "heldouts.tsv", heldouts)
    assignments = xray_fields(database, sites)
    baseline = read_stream(args.openxc7, part, run / "no_ecc.bit")
    if baseline & set(assignments.values()):
        raise ValueError("A RAM ECC control is set in the disabled baseline")
    control_hashes = {}
    for case, settings in controls.items():
        path = run / f"{case}.bit"
        observed = read_stream(args.openxc7, part, path) if case != "no_ecc" else baseline
        if changes(baseline, observed) != expected_changes(settings, assignments):
            raise ValueError(f"Complete frame data differs from the Project X-Ray controls in {case}")
        control_hashes[case] = digest(path)

    predictions = {case: expected_changes(settings, assignments) for case, settings in heldouts.items()}
    manifest = {**TOOL, "scope": "RAMB36E1 read and write ECC with registered outputs disabled in 72-bit SDP",
                "site_types": {site: kind for site, (kind, _) in sites.items()},
                "site_inventory_sha256": digest(args.inventory), "part_yaml_sha256": digest(part),
                "source_sha256": digest(run / "probe.v"), "checkpoint_sha256": digest(run / "reference.dcp"),
                "route_counts": route_counts(run / "route-status.rpt"),
                "control_matrix_sha256": digest(run / "controls.tsv"), "control_bitstreams_sha256": control_hashes,
                "heldout_matrix_sha256": digest(run / "heldouts.tsv"),
                "driver_sha256": digest(Path(__file__).with_name("sweep_hardblock_attributes.tcl")),
                "xray_field_positions": {site: {field: position(assignments[site, field]) for field in FIELDS}
                                         for site in sites},
                "held_out_changes": {case: to_absolute(fields) for case, fields in predictions.items()}}
    plan = run / "predictions.json"
    if args.phase == "predict":
        with plan.open("x") as output:
            output.write(json_text(manifest))
        return
    if json.loads(plan.read_text()) != manifest:
        raise ValueError("The prospective RAM ECC predictions changed")
    heldout = run / "heldout"
    check_matrix(heldout / "settings.tsv", heldouts)
    heldout_hashes = {}
    for case, expected in predictions.items():
        path = heldout / f"{case}.bit"
        if changes(baseline, read_stream(args.openxc7, part, path)) != expected:
            raise ValueError(f"Complete frame data differs from the prediction for {case}")
        heldout_hashes[case] = digest(path)
    measured = dict.fromkeys(assignments.values(), 1)
    record = {**manifest, "status": "controlled-ram36-sdp-ecc-verified", "prediction_sha256": digest(plan),
              "effective_heldout_matrix_sha256": digest(heldout / "settings.tsv"),
              "held_out_bitstreams_sha256": heldout_hashes, "positions": len(measured),
              "controlled_frame_masks": compact_masks(measured)}
    (run / "verification.json").write_text(json_text(record))
    print(f"Verified {len(measured)} RAM ECC positions and {len(predictions)} complete held-out frame deltas")


if __name__ == "__main__":
    main()
