#!/usr/bin/env python3
"""Check 50 percent integer CLKOUT1 divide settings before and after bitgen."""

import argparse
import csv
import json
from pathlib import Path
from shutil import copyfile

from prjxray.db import Database

from compare_fasm_replay import route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


TILE = "CMT_TOP_L_LOWER_B_X106Y9"
REGISTERS = (("CLKOUT1_CLKOUT1_HIGH_TIME", 6), ("CLKOUT1_CLKOUT1_LOW_TIME", 6),
             ("CLKOUT1_CLKOUT2_EDGE", 1), ("CLKOUT1_CLKOUT2_NO_COUNT", 1))
ODD = (3, 7, 25, 47)
CLOCK_SITE = "MMCME2_ADV_X1Y0"
CONTROLS = (("base", ""), ("narrow", "BANDWIDTH LOW"), ("wide", "BANDWIDTH HIGH"),
            ("mult9", "CLKFBOUT_MULT_F 9.0"), ("mult11", "CLKFBOUT_MULT_F 11.0"),
            ("divider2", "DIVCLK_DIVIDE 2 CLKFBOUT_MULT_F 20.0"), ("fractional0", "CLKOUT0_DIVIDE_F 10.125"),
            ("phase0", "CLKOUT0_PHASE 22.5"), ("phase1", "CLKOUT1_PHASE 45.0"),
            ("phase3", "CLKOUT3_PHASE -90.0"), ("duty0", "CLKOUT0_DUTY_CYCLE 0.4"),
            ("duty2", "CLKOUT2_DUTY_CYCLE 0.4"), ("cascade", "CLKOUT4_CASCADE TRUE"),
            ("fine0", "CLKOUT0_USE_FINE_PS TRUE"), ("startup", "STARTUP_WAIT TRUE"))


def fields(grid, divider):
    info = grid.gridinfo_at_tilename(TILE)
    mapper = grid.get_tile_segbits_at_tilename(TILE)
    high, edge = divmod(divider, 2)
    output = {}
    for (name, length), value in zip(REGISTERS, (high, high + edge, edge, 0)):
        for bit in range(length):
            (_, record), = mapper.feature_to_bits(info.bits, f"{info.tile_type}.MMCME2_ADV.{name}", bit)
            coord = f"{record.word_column:08x}", record.word_bit // 32, record.word_bit % 32
            if coord in output:
                raise ValueError(f"Clock divider fields overlap at {coord}")
            output[coord] = int(bool(value & (1 << bit)) == record.isset)
    return output


def open_source(divider):
    source = Path(__file__).with_name("mmcm_controls_probe.v").read_text()
    source = source.replace(".CLKOUT1_DIVIDE(20)", f".CLKOUT1_DIVIDE({divider})")
    source = source.replace("    for (genvar index =", "    genvar index;\n    generate for (index =")
    return source.replace("    end\n    assign led", "    end endgenerate\n    assign led")


def verify_open(mmcm, build, openxc7, part, grid, divider):
    module, = json.loads((build / "routed.json").read_text())["modules"].values()
    primitive = module["cells"]["clocks"]
    if (primitive["type"] != "MMCME2_ADV_MMCME2_ADV"
            or primitive["attributes"]["NEXTPNR_BEL"] != f"{CLOCK_SITE}/MMCME2_ADV"
            or int(primitive["parameters"]["CLKOUT1_DIVIDE"], 2) != divider
            or (build / "source.v").read_text() != open_source(divider)):
        raise ValueError("The open build uses a different MMCM site or divider")
    record = mmcm / "divider-verification.json"
    model = json.loads(record.read_text())
    name = f"divider1_{divider}"
    reference = mmcm / f"{name}.bit"
    if (model["status"] != "controlled-mmcm-clock-divider-verified"
            or model["held_out_bitstreams_sha256"][name] != digest(reference)):
        raise ValueError("Expected an independently verified MMCM divider bitstream")
    bitstream = build / "design.bit"
    actual = read_stream(openxc7, part, bitstream)
    expected = read_stream(openxc7, part, reference)
    wanted = fields(grid, divider)
    if any((coord in actual) != value or (coord in expected) != value for coord, value in wanted.items()):
        raise ValueError("The scoped open MMCM divider fields differ from Vivado")
    for payload in build.glob("encoder.*/project.bin"):
        if (payload.parent / "artifacts.sha256").is_file() and digest(payload) == digest(payload.with_name("reference.bin")):
            break
    else:
        raise ValueError("Missing byte-exact Rust assembly for the MMCM build")
    result = {**TOOL, "status": "absolute-mmcm-clkout1-integer-divider-fields-match", "divider": divider,
              "site": CLOCK_SITE, "positions_checked": len(wanted), "configuration": to_absolute(wanted),
              "model_sha256": digest(record), "vivado_bitstream_sha256": digest(reference),
              "open_bitstream_sha256": digest(bitstream), "project_encoder_payload_sha256": digest(payload),
              "source_sha256": digest(build / "source.v"), "constraints_sha256": digest(build / "constraints.xdc"),
              "routed_sha256": digest(build / "routed.json"), "feature_ledger_sha256": digest(build / "feature-ledger.tsv")}
    print(json_text(result), end="")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "predict", "verify", "prepare-open", "verify-open"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--sdr-reference", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--divider", type=int, choices=ODD)
    parser.add_argument("--build", type=Path)
    args = parser.parse_args()
    mmcm, openxc7 = args.run, args.openxc7
    if args.phase.endswith("-open") and args.divider is None:
        parser.error("Open assembly requires an independently verified odd divider")
    if args.phase == "prepare-open":
        mmcm.mkdir()
        (mmcm / "probe.v").write_text(open_source(args.divider))
        constraints = Path(__file__).with_name("basys3.xdc").read_text()
        (mmcm / "pins.xdc").write_text(constraints + f"set_property BEL {CLOCK_SITE}/MMCME2_ADV [get_cells clocks]\n")
        return
    if args.phase == "prepare":
        mmcm.mkdir()
        source = Path(__file__).parent
        copyfile(source / "mmcm_controls_probe.v", mmcm / "probe.v")
        copyfile(source / "mmcm_controls_sweep.tcl", mmcm / "sweep.tcl")
        controls = (*CONTROLS, *((f"divider1_{n}", f"CLKOUT1_DIVIDE {n}") for n in ODD))
        (mmcm / "controls-expanded.tsv").write_text("".join(f"{case}\t{settings}\n" for case, settings in controls))
        return
    root = xc7target.database(openxc7)
    part = root / PART / "part.yaml"
    grid = Database(str(root), PART).grid()
    if args.phase == "verify-open":
        if args.build is None:
            parser.error("verify-open requires an OpenXC7 build directory")
        verify_open(mmcm, args.build, openxc7, part, grid, args.divider)
        return
    if args.sdr_reference is None:
        parser.error("predict and verify require the verified SDR fixture directory")
    sdr = args.sdr_reference
    baseline = read_stream(openxc7, part, mmcm / "reference.bit")
    if any((coord in baseline) != value for coord, value in fields(grid, 20).items()):
        raise ValueError("The native CLKOUT1 divide-20 reference differs from its fields")

    even = {}
    measured = set()
    for fixture in ("calibration", "transfer"):
        source_bit = sdr / fixture / "sdr2.bit"
        base = read_stream(openxc7, part, source_bit)
        for width in range(2, 9):
            path = sdr / fixture / f"sdr{width}.bit"
            image = read_stream(openxc7, part, path)
            predicted = fields(grid, width * 10)
            if any((coord in image) != value for coord, value in predicted.items()):
                raise ValueError(f"CLKOUT1 divider assignment differs in {path}")
            measured.update((base ^ image) & predicted.keys())
            even[f"{fixture}/{path.name}"] = digest(path)
    expected = {f"divider1_{divide}": {coord: value for coord, value in fields(grid, divide).items()
                                       if (coord in baseline) != value} for divide in ODD}
    plan = {**TOOL, "scope": "MMCM CLKOUT1 integer division with 50 percent duty cycle at MMCME2_ADV_X1Y0",
            "model_source": "AMD XAPP888 v1.8 divider group and Project X-Ray frame placement",
            "part_yaml_sha256": digest(part), "calibration_bitstreams_sha256": even,
            "checkpoint_sha256": digest(mmcm / "reference.dcp"), "reference_bitstream_sha256": digest(mmcm / "reference.bit"),
            "driver_sha256": digest(mmcm / "sweep.tcl"), "case_matrix_sha256": digest(mmcm / "controls-expanded.tsv"),
            "route_counts": route_counts(mmcm / "route-status.rpt"),
            "predicted_frame_deltas": {case: to_absolute(delta) for case, delta in expected.items()}}
    manifest = mmcm / "divider-predictions.json"
    if args.phase == "predict":
        with manifest.open("x") as output:
            output.write(json_text(plan))
        return
    if json.loads(manifest.read_text()) != plan:
        raise ValueError("Saved MMCM divider predictions changed")
    with (mmcm / "settings.tsv").open() as rows:
        settings = {row["case"]: row for row in csv.DictReader(rows, delimiter="\t")}
    bitstreams = {}
    for case, delta in expected.items():
        if settings[case]["status"] != "generated":
            raise ValueError(f"Vivado did not generate {case}")
        path = mmcm / f"{case}.bit"
        actual = changes(baseline, read_stream(openxc7, part, path))
        if actual != delta:
            raise ValueError(f"Complete frame changes differ for {case}: {to_absolute(actual)}")
        bitstreams[case] = digest(path)
        measured.update(delta)
    record = {**plan, "status": "controlled-mmcm-clock-divider-verified", "prediction_sha256": digest(manifest),
              "held_out_bitstreams_sha256": bitstreams, "positions": len(measured),
              "controlled_frame_masks": compact_masks(measured)}
    (mmcm / "divider-verification.json").write_text(json_text(record))
    print(f"Verified {len(measured)} CLKOUT1 positions and {len(expected)} complete odd-divider frame deltas")


if __name__ == "__main__":
    main()
