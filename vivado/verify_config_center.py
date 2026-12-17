#!/usr/bin/env python3
"""Measure and cross-check Basys 3 ICAP width and configuration block presence."""

import argparse
import json
from pathlib import Path
import re
import subprocess

from compare_fasm_replay import coordinate, position, route_counts
from slicem_wide_ram import PART, TOOL, checked_bits, digest, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


TILE = "CFG_CENTER_MID_X46Y32"
FORK = "8a0a5e656e49d292fd845bceab11401158aa2559"
ICAP = "ICAP.IN_USE"
DNA = "DNA_PORT.IN_USE"
WIDTH16 = "ICAP.ICAP_WIDTH_X16"
WIDTH8 = "ICAP.ICAP_WIDTH_X8"
CONTROL_CASES = {"base": (), "icap32": (ICAP,), "icap16": (ICAP, WIDTH16), "icap8": (ICAP, WIDTH8),
                 "dna": (DNA,), "combined": (ICAP, WIDTH16, DNA)}
TRANSFER_CASES = {"base": (), "icap32": (ICAP,), "dna": (DNA,), "combined": (ICAP, WIDTH8, DNA)}


def fixture(features):
    text = """module cfg_center_probe(input wire clk, switch0, switch1, output wire led);
    wire icap_data, dna_data;
"""
    if ICAP in features:
        width = "X8" if WIDTH8 in features else "X32"
        text += f"""    wire [31:0] configuration_output;
    (* DONT_TOUCH = "TRUE", LOC = "ICAP_X0Y0" *)
    ICAPE2 #(.ICAP_WIDTH("{width}")) fixture_icap (
        .CLK(clk), .CSIB(1'b1), .RDWRB(1'b1),
        .I(32'b0), .O(configuration_output)
    );
    assign icap_data = configuration_output[0];
"""
    else:
        text += "    assign icap_data = switch0;\n"
    if DNA in features:
        text += """    (* DONT_TOUCH = "TRUE", LOC = "DNA_PORT_X0Y0" *)
    DNA_PORT fixture_dna (
        .CLK(clk), .DIN(1'b0), .READ(switch0), .SHIFT(switch1), .DOUT(dna_data)
    );
"""
    else:
        text += "    assign dna_data = switch1;\n"
    return text + """    reg state = 1'b0;
    always @(posedge clk) state <= icap_data ^ dna_data ^ switch0 ^ state;
    assign led = state;
endmodule
"""


def predictions(calibration, openxc7, layout):
    decoded = {label: read_stream(openxc7, layout, calibration / f"{label}.bit") for label in CONTROL_CASES}
    bounds = {(f"0040091{minor}", word) for minor in ("a", "b") for word in (68, 69)}
    mapped = {feature: {key: value for key, value in changes(decoded["base"], decoded[label]).items()
                        if key[:2] in bounds} for feature, label in ((ICAP, "icap32"), (DNA, "dna"))}
    for feature, label in ((WIDTH16, "icap16"), (WIDTH8, "icap8")):
        if (calibration / f"{label}-pips.tsv").read_bytes() != (calibration / "icap32-pips.tsv").read_bytes():
            raise ValueError(f"ICAP width routing changed in {label}")
        mapped[feature] = changes(decoded["icap32"], decoded[label])
    if any(len(fields) != 3 or any(key[:2] not in bounds or value != 1 for key, value in fields.items())
           for fields in mapped.values()):
        raise ValueError("Each independent configuration control must set three measured fields")
    fields = {name: sorted(map(position, values)) for name, values in mapped.items()}
    repository = openxc7 / "share/prjxray-db"
    fork = subprocess.check_output(["git", "-C", repository, "show", f"{FORK}:{xc7target.family()}/segbits_cfg_center_mid.db"], text=True)
    rows = {row[0]: row[1:] for line in fork.splitlines() if (row := line.split())}
    before = []
    for encoded in rows[f"CFG_CENTER_MID.{ICAP}"]:
        minor, bit = map(int, encoded.split("_"))
        before.append(position((f"{0x00400900 + minor:08x}", bit // 32, bit % 32)))
    if any(set(before) & set(positions) for positions in fields.values()) or len(set().union(*fields.values())) != 12:
        raise ValueError("The extracted ICAP placement fields do not differ from the fork")
    scope = set(before).union(*fields.values())

    def expected(features):
        active = set().union(*(fields[name] for name in features))
        return {key: int(key in active) for key in sorted(scope)}

    for label, features in CONTROL_CASES.items():
        checked_bits(decoded[label], {coordinate(k): v for k, v in expected(features).items()}, label)
    return {"part": PART, "tile": TILE, "tool": "Vivado 2026.2 SW build 6713330", "source_fields": fields,
            "fork_presence_fields_expected_clear": sorted(before),
            "cases": {name: expected(features) for name, features in TRANSFER_CASES.items()}}


def verify(run, calibration, openxc7, layout, plan):
    proofs = {}
    base = read_stream(openxc7, layout, run / "base/reference.bit")
    for name, features in TRANSFER_CASES.items():
        folder = run / name
        if ((folder / "probe.v").read_text() != fixture(features)
                or not re.search(r"SW Build 6713330 ", (folder / "native.log").read_text())):
            raise ValueError(f"The held-out experiment changed in {name}")
        routing = route_counts(folder / "route-status.rpt")
        raw = read_stream(openxc7, layout, folder / "reference.bit")
        expected = plan["cases"][name]
        checked_bits(raw, {coordinate(key): value for key, value in expected.items()}, name)
        difference = changes(base, raw)
        expected_delta = {key: value for key, value in expected.items() if value != plan["cases"]["base"][key]}
        if {position(key): value for key, value in difference.items() if position(key) in expected} != expected_delta:
            raise ValueError(f"Unexpected signed configuration-center changes in {name}")
        proofs[name] = {"configuration_fields": expected, "entire_frame_delta_positions": len(difference),
                        "route_counts": routing, "artifacts_sha256": {key: digest(folder / key) for key in
                            ("probe.v", "reference.dcp", "reference.bit", "route-status.rpt")}}
    occupied = set().union(*(set(map(coordinate, fields)) for fields in plan["source_fields"].values()))
    return {**TOOL, "status": "controlled-config-center-verified", "tile": TILE, "source_fields": plan["source_fields"],
            "scope": "ICAP presence and width and DNA_PORT presence at the Basys 3 configuration center",
            "upstream_fork_revision": FORK, "upstream_fork_presence_fields_expected_clear": plan["fork_presence_fields_expected_clear"],
            "predictions_sha256": digest(run / "predictions.json"), "held_out_cases": proofs,
            "fixed_route_width_calibration_sha256": {name: {
                f"{name}.{suffix}": digest(calibration / f"{name}.{suffix}") for suffix in ("bit", "dcp")
            } for name in CONTROL_CASES}, "controlled_frame_masks": compact_masks(occupied)}


def verify_open(run, build, case, openxc7, layout, plan, uncorrected):
    if (build / "source.v").read_text() != fixture(TRANSFER_CASES[case]):
        raise ValueError("The open design differs from the held-out fixture")
    expected = {coordinate(k): value for k, value in plan["cases"][case].items()}
    stream = build / "design.bit"
    observed = read_stream(openxc7, layout, stream)
    checked_bits(observed, expected, f"open {case} configuration center")
    for payload in build.glob("encoder.*/project.bin"):
        if (payload.parent / "artifacts.sha256").is_file() and digest(payload) == digest(payload.with_name("reference.bin")):
            break
    else:
        raise ValueError("The open configuration center fixture needs a byte-exact Rust payload")
    proof = {"case": case, "frame_fields": to_absolute(expected), "open_bitstream_sha256": digest(stream),
             "vivado_bitstream_sha256": digest(run / case / "reference.bit"), "rust_payload_sha256": digest(payload),
             "open_feature_ledger_sha256": digest(build / "feature-ledger.tsv")}
    if uncorrected:
        for key in ("source.v", "constraints.xdc", "routed.json", "design.fasm"):
            if digest(uncorrected / key) != digest(build / key):
                raise ValueError(f"The uncorrected OpenXC7 comparison changed {key}")
        earlier = uncorrected / "design.bit"
        delta = changes(read_stream(openxc7, layout, earlier), observed)
        presence = {coordinate(key): 1 for name in TRANSFER_CASES[case] if name in (ICAP, DNA)
                    for key in plan["source_fields"][name]}
        if delta != presence:
            raise ValueError(f"The complete OpenXC7 assembly difference differs in {case}")
        proof.update(uncorrected_bitstream_sha256=digest(earlier), complete_assembly_delta=to_absolute(delta))
    return proof


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "predict", "verify", "verify-open"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--calibration", type=Path)
    parser.add_argument("--case", choices=TRANSFER_CASES)
    parser.add_argument("--build", type=Path)
    parser.add_argument("--uncorrected-build", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if args.phase == "prepare":
        args.run.mkdir()
        for name, features in TRANSFER_CASES.items():
            folder = args.run / name
            folder.mkdir()
            (folder / "probe.v").write_text(fixture(features))
        return
    if not args.calibration:
        parser.error("Provide the fixed-route calibration directory")
    layout = xc7target.database(args.openxc7) / PART / "part.yaml"
    plan = predictions(args.calibration, args.openxc7, layout)
    saved = args.run / "predictions.json"
    if args.phase == "predict":
        with saved.open("x") as output:
            output.write(json_text(plan))
        return
    if json.loads(saved.read_text()) != plan:
        raise ValueError("The configuration center predictions differ from the calibration")
    proof = verify(args.run, args.calibration, args.openxc7, layout, plan)
    if args.phase == "verify-open":
        if not args.case or not args.build:
            parser.error("Provide the open build and its held-out case")
        proof = verify_open(args.run, args.build, args.case, args.openxc7, layout, plan, args.uncorrected_build)
    print(json_text(proof), end="")


if __name__ == "__main__":
    main()
