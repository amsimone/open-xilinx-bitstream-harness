#!/usr/bin/env python3
"""Predict the Basys 3 COR0 startup fields and check the entire assembled payload."""

import argparse
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from verify_configuration_crc import PART, digest, write_frame_ledger
import xc7target


DEFAULT = 0x02003FE5
PHASES = {str(index): index - 1 for index in range(1, 7)}
WAIT = {str(index): index for index in range(7)} | {"nowait": 7}
PHASE_OR_DONE = PHASES | {"done": 6}
FIELDS = {
    "DONEPIPE": (25, 1, {"no": 0, "yes": 1}),
    "STARTUPCLK": (15, 2, {"cclk": 0, "jtagclk": 2}),
    "DONE_CYCLE": (12, 3, PHASES),
    "MATCH_CYCLE": (9, 3, WAIT),
    "LCK_CYCLE": (6, 3, WAIT),
    "GTS_CYCLE": (3, 3, PHASE_OR_DONE),
    "GWE_CYCLE": (0, 3, PHASE_OR_DONE),
}
LOWER = {
    "base": {},
    "done_pipe": {"DONEPIPE": "No"},
    "done_cycle": {"DONE_CYCLE": "2"},
    "gts_cycle": {"GTS_CYCLE": "3"},
    "gwe_cycle": {"GWE_CYCLE": "4"},
    "lock_cycle": {"LCK_CYCLE": "2"},
    "match_cycle": {"MATCH_CYCLE": "4"},
    "clock_source": {"STARTUPCLK": "JtagClk"},
}
UPPER = {
    "base": {},
    "mixed": {"DONEPIPE": "No", "DONE_CYCLE": "3", "GTS_CYCLE": "4", "GWE_CYCLE": "Done",
              "LCK_CYCLE": "4", "MATCH_CYCLE": "3", "STARTUPCLK": "JtagClk"},
    "mixed2": {"DONE_CYCLE": "5", "GTS_CYCLE": "Done", "GWE_CYCLE": "5", "LCK_CYCLE": "3", "MATCH_CYCLE": "5"},
}
REGIONS = {"lower": LOWER, "upper": UPPER}
USER_CLOCK_FIXTURE = """module user_startup_probe(input wire clk, switch0, switch1, output wire led);
    wire start_complete;
    reg state = 1'b0;
    (* DONT_TOUCH = "TRUE" *) STARTUPE2 startup (
        .CLK(clk), .GSR(1'b0), .GTS(1'b0), .KEYCLEARB(1'b1), .PACK(1'b0),
        .USRCCLKO(1'b0), .USRCCLKTS(1'b1), .USRDONEO(1'b1), .USRDONETS(1'b1),
        .EOS(start_complete)
    );
    always @(posedge clk) state <= state ^ switch0 ^ switch1;
    assign led = state ^ start_complete;
endmodule
"""


def plan():
    regions = {}
    for region, cases in REGIONS.items():
        result = {}
        for name, settings in cases.items():
            word = DEFAULT
            for key, value in settings.items():
                shift, width, encodings = FIELDS[key]
                word &= ~(((1 << width) - 1) << shift)
                word |= encodings[value.lower()] << shift
            result[name] = {"properties": {f"BITSTREAM.STARTUP.{key}": value for key, value in settings.items()},
                            "predicted_cor0": f"{word:08x}", "xor_vs_default": f"{word ^ DEFAULT:08x}"}
        regions[region] = result
    return {"part": PART, "vivado": "2026.2", "build": 6713330, "cor0_register": 9,
            "official_source": "https://docs.amd.com/api/khub/documents/FOs3lXmlcWxBhTIFxVKyGA/content#page=108",
            "default_cor0": f"{DEFAULT:08x}", "cases": regions}


def user_clock_plan():
    cases = {}
    for name, active in (("connected", True), ("tied-low", False)):
        values = {"base": (None, DEFAULT | (0x8000 if active else 0))}
        if active:
            values["user"] = "UserClk", DEFAULT | 0x8000
        values["jtag"] = "JtagClk", DEFAULT | 0x10000
        cases[name] = {case: {"properties": {"BITSTREAM.STARTUP.STARTUPCLK": property_value} if property_value else {},
                              "predicted_cor0": f"{value:08x}", "xor_vs_default": f"{value ^ DEFAULT:08x}"}
                       for case, (property_value, value) in values.items()}
    return {**plan(), "scope": "Explicit and inferred startup clocks with active and tied STARTUPE2 clock inputs",
            "cases": cases}


def user_clock_fixture(name):
    if name == "connected":
        return USER_CLOCK_FIXTURE
    return USER_CLOCK_FIXTURE.replace(".CLK(clk)", ".CLK(1'b0)")


def case_table(cases):
    lines = []
    for name, values in cases.items():
        fields = [name]
        for key, value in values["properties"].items():
            fields.extend((key, value))
        lines.append("\t".join(fields))
    return "\n".join(lines) + "\n"


def verify(run, codec, openxc7, model):
    project = Path(__file__).resolve().parents[1]
    part = xc7target.database(openxc7) / PART / "part.yaml"
    bitread = openxc7 / "bin/bitread"
    observed = {}
    with TemporaryDirectory(prefix="startup-assembly.", dir=run) as temporary:
        workspace = Path(temporary)
        layout = workspace / "part-layout.txt"
        subprocess.run([openxc7 / "venv/bin/python", project / "openxc7/export-part-layout.py",
                        part, layout], check=True)
        for name, cases in model["cases"].items():
            source = run / name
            table = source / "cases.tsv"
            log = (source / "native.log").read_text()
            checkpoints = set(re.findall(r"^Command: open_checkpoint (.+)$", log, re.MULTILINE))
            if table.read_text() != case_table(cases) or "SW Build 6713330 " not in log or len(checkpoints) != 1:
                raise ValueError(f"Unexpected startup control inputs for {name}")
            if name in ("connected", "tied-low"):
                auto = "Designutils 12-1515" in log
                if (source / "probe.v").read_text() != user_clock_fixture(name) or auto != (name == "connected"):
                    raise ValueError(f"Unexpected STARTUPE2 clock inference for {name}")
            checkpoint = source / checkpoints.pop()
            ledger = workspace / f"{name}-frames.tsv"
            write_frame_ledger(bitread, part, source / "base.bit", ledger)
            if name == "upper":
                cases = {**cases, "mixed-crc": cases["mixed"]}
            captures = {}
            for case, values in cases.items():
                prefix = workspace / f"{name}-{case}"
                expected = prefix.with_suffix(".reference.bin")
                rebuilt = prefix.with_suffix(".generated.bin")
                bitstream = source / f"{case}.bit"
                subprocess.run([codec, "payload", bitstream, expected], check=True)
                crc_on = case.endswith("-crc")
                flags = ["--crc"] if crc_on else []
                subprocess.run([codec, "assemble-basys3", *flags, "--startup-cor0", values["predicted_cor0"],
                                layout, ledger, rebuilt], check=True)
                if rebuilt.read_bytes() != expected.read_bytes():
                    raise ValueError(f"The whole payload differs for {name}/{case}")
                result = {"cor0": values["predicted_cor0"], "bitstream_sha256": digest(bitstream),
                          "raw_payload_sha256": digest(rebuilt)}
                if crc_on:
                    checks = subprocess.check_output([codec, "verify-crc", rebuilt], text=True).strip()
                    if checks != "Verified 2 configuration CRC checks":
                        raise ValueError(f"Unexpected CRC verification for {name}/{case}")
                    result["configuration_crc_checks"] = 2
                captures[case] = result
            observed[name] = {"cases_sha256": digest(table), "checkpoint_sha256": digest(checkpoint),
                              "frame_ledger_sha256": digest(ledger), "payloads": captures}
            if name in ("connected", "tied-low"):
                observed[name]["source_sha256"] = digest(source / "probe.v")
        layout_hash = digest(layout)
    flags = 0
    for cases in model["cases"].values():
        for case in cases.values():
            flags |= int(case["xor_vs_default"], 16)
    return {**model, "status": "configuration-startup-payload-verified",
            "scope": model.get("scope", "Whole raw payloads from the two fixed-route Basys 3 startup profiles"),
            "cor0_positions_changed": [bit for bit in range(32) if flags & (1 << bit)],
            "predictions_sha256": digest(run / "predictions.json"), "part_layout_sha256": layout_hash,
            "frame_decoder_part_yaml_sha256": digest(part), "verification": observed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--codec", type=Path)
    parser.add_argument("--user-clock", action="store_true", help="check STARTUPE2 clock inference")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    expected = user_clock_plan() if args.user_clock else plan()
    path = args.run / "predictions.json"
    if args.phase == "prepare":
        args.run.mkdir()
        for name, cases in expected["cases"].items():
            folder = args.run / name
            folder.mkdir()
            (folder / "cases.tsv").write_text(case_table(cases))
            if args.user_clock:
                (folder / "probe.v").write_text(user_clock_fixture(name))
        path.write_text(json.dumps(expected, indent=2, sort_keys=True) + "\n")
        return
    if not args.codec:
        parser.error("Verification needs the Rust bitstream codec")
    if json.loads(path.read_text()) != expected:
        raise ValueError("The recorded startup predictions differ from the expected register settings")
    record = verify(args.run, args.codec.resolve(strict=True), args.openxc7, expected)
    print(json.dumps(record, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
