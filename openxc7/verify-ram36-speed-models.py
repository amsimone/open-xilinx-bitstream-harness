#!/usr/bin/env python3
"""Compare inherited BRAM speed models with the routed registered RAMB36E1."""

import argparse
import importlib.util
import json
from pathlib import Path

from fixed_route_timing import picoseconds
from prjxray_corrections import digest


CORNERS = ("fast", "slow")
CLOCK_A, CLOCK_B = "CLKARDCLK", "CLKBWRCLK"
PREFIX = "bel_d_rambfifo36e1_"
TDP_NO_ECC = "en_ecc_read_false_en_ecc_write_false_ram_mode_ramb18tdp_u"
CHECKS = {
    ("ENARDEN", CLOCK_A): "enardenu_clkardclku_isfifo_false",
    ("ENBWREN", CLOCK_B): "enbwrenu_clkbwrclku_isfifo_false",
    ("REGCEAREGCE", CLOCK_A): "regceal_clkardclkl_doa_reg_u_1",
    ("REGCEB", CLOCK_B): "regcebu_clkbwrclku_dob_reg_u_1",
    ("RSTRAMARSTRAM", CLOCK_A): "rstramau_clkardclku_isfifo_false",
    ("RSTRAMB", CLOCK_B): "rstrambu_clkbwrclku_isfifo_false",
    ("RSTREGARSTREG", CLOCK_A): "rstregau_clkardclku_doa_reg_u_1",
    ("RSTREGB", CLOCK_B): "rstregbu_clkbwrclku_dob_reg_u_1",
    ("DIADI[31:0]", CLOCK_A): f"diadiu_clkardclku_{TDP_NO_ECC}_write_mode_u_rf",
    ("DIPADIP[3:0]", CLOCK_A): f"dipadipu_clkardclku_{TDP_NO_ECC}_write_mode_u_rf",
    ("DIBDI[31:0]", CLOCK_B): f"dibdiu_clkbwrclku_{TDP_NO_ECC}_write_mode_u_nc",
    ("DIPBDIP[3:0]", CLOCK_B): f"dipbdipu_clkbwrclku_{TDP_NO_ECC}_write_mode_u_nc",
    ("WEA[3:0]", CLOCK_A): "weau_clkardclku",
    ("WEBWE[7:0]", CLOCK_B): "webu_clkbwrclku",
}
OUTPUTS = {
    (CLOCK_A, "DOADO[31:0]"): "clkardclku_doadou_en_ecc_read_false_ram_mode_u_ramb18tdp_u_doa_reg_u_1",
    (CLOCK_A, "DOPADOP[3:0]"): "clkardclku_dopadopu_en_ecc_read_false_ram_mode_u_ramb18tdp_u_doa_reg_u_1",
    (CLOCK_B, "DOBDO[31:0]"): "clkbwrclku_dobdou_en_ecc_read_false_ram_mode_u_ramb18tdp_u_dob_reg_u_1",
    (CLOCK_B, "DOPBDOP[3:0]"): "clkbwrclku_dopbdopu_en_ecc_read_false_ram_mode_u_ramb18tdp_u_dob_reg_u_1",
}
PENDING = {("ADDRARDADDR[15:0]", CLOCK_A), ("ADDRBWRADDR[15:0]", CLOCK_B),
           ("INJECTDBITERR", CLOCK_B), ("INJECTSBITERR", CLOCK_B)}


def models(dump, parser_path):
    spec = importlib.util.spec_from_file_location("xray_tim2json", parser_path)
    parser = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(parser)
    names = set(OUTPUTS.values()) | {f"{model}_{check}" for model in CHECKS.values() for check in ("setup", "hold")}
    result = {}
    for tile, site, _, name, timing in parser.parse_raw_timing(dump):
        model = name.split(":", 1)[0].removeprefix(PREFIX)
        if (tile, site) != ("BRAM_L", "RAMB18E1") or model not in names:
            continue
        fields = dict(timing)
        corners = {corner: [picoseconds(fields[f"{corner.upper()}_{bound}"]) for bound in ("MIN", "MAX")]
                   for corner in CORNERS}
        if model in result and result[model] != corners:
            raise ValueError(f"Conflicting native model values for {model}")
        result[model] = corners
    if result.keys() != names:
        raise ValueError(f"Missing BRAM models: {sorted(names - result.keys())}")
    return result


def verify(fixture, report, values):
    instance, = fixture["cells"]
    placement = fixture["cells"][instance]
    expected = {**placement["parameters"], "REF_NAME": "RAMB36E1", "LOC": placement["site"],
                "WRITE_MODE_A": "READ_FIRST", "WRITE_MODE_B": "NO_CHANGE", "EN_ECC_READ": "0", "EN_ECC_WRITE": "0"}
    actual = {row[0]: row[3] for line in report.read_text().splitlines()
              if (row := line.split()) and row[0] in expected}
    if actual != expected:
        raise ValueError(f"Unexpected native RAMB36E1 parameters: {actual}")
    for corner in CORNERS:
        rows = fixture["corners"][corner][instance]
        outputs = {(row[1], row[2]): row[3:] for row in rows if row[0] == "IOPATH"}
        checks = {(row[1][0], row[1][1], row[2][1]): row[3:] for row in rows if row[0] == "SETUPHOLD"
                  and row[2][0] == "posedge"}
        if outputs.keys() != OUTPUTS.keys() or checks.keys() != {
                (edge, data, clock) for data, clock in CHECKS.keys() | PENDING for edge in ("posedge", "negedge")}:
            raise ValueError(f"Unexpected {corner} native timing arc inventory")
        for output, model in OUTPUTS.items():
            if any(edge[::2] != values[model][corner] for edge in outputs[output]):
                raise ValueError(f"Native {corner} clock-to-output differs at {output}")
        for (data, clock), model in CHECKS.items():
            for edge in ("posedge", "negedge"):
                setup, hold = checks[edge, data, clock]
                if setup[::2] != values[f"{model}_setup"][corner] or hold[2] != values[f"{model}_hold"][corner][1]:
                    raise ValueError(f"Native {corner} setup or hold differs at {data}")
    return actual


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("timing_dump", "observations", "native_properties"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    source = args.openxc7 / "src/prjxray/fuzzers/007-timing/bel/tim2json.py"
    reference = json.loads(args.observations.read_text())
    values = models(args.timing_dump, source)
    properties = verify(reference["fixtures"]["ram"], args.native_properties, values)
    result = {
        **{key: reference[key] for key in ("part", "vivado", "vivado_build")},
        "status": "native-registered-ram36-speed-model-aliases-crosschecked", "units": "ps",
        "tile_type": "BRAM_L", "models": {PREFIX + name: timing for name, timing in values.items()},
        "native_properties": properties, "native_properties_sha256": digest(args.native_properties),
        "observations_sha256": digest(args.observations), "timing_dump_sha256": digest(args.timing_dump),
        "parser_sha256": digest(source), "verifier_sha256": digest(Path(__file__)),
        "checked_input_groups": [{"pin": data, "clock": clock, "model": PREFIX + model}
                                 for (data, clock), model in sorted(CHECKS.items())],
        "checked_output_groups": [{"pin": output, "clock": clock, "model": PREFIX + model}
                                  for (clock, output), model in sorted(OUTPUTS.items())],
        "pending_input_groups": [{"pin": data, "clock": clock} for data, clock in sorted(PENDING)],
    }
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
