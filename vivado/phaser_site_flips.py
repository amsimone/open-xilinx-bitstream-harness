#!/usr/bin/env python3
"""Give the PHASER_IN positions of the Basys 3 part evidence at their own place.

generate <region> <folder> <block fields record> <database comparison record>
    write probe.v and predictions.json for phaser_site_flips.tcl
check <record.json> <asked positions.json> <folder> ...
    compare every bitstream with the reference and write the record

The CMT_COLUMN rows of basys3-block-fields.json and the HCLK_CMT_L rows of basys3-database-comparison-8d6875c.json predict which positions every change flips
and which way. predictions.json exists before the bitstreams, and its checksum goes into the record.
"""

import argparse
import hashlib
import json
from pathlib import Path
import re

from slicem_wide_ram import TOOL, read_stream
from verify_ram_reference import compact_masks

HEAD = """module phaser_site_probe(input wire clk, input wire switch0, input wire switch1, output wire [3:0] led);
    wire osc, system_clock, feedback, raw_feedback, frequency_ref, memory_ref, locked;
    wire [3:0] line, regional;
    IBUF oscillator (.I(clk), .O(osc));
    BUFG system_buffer (.I(osc), .O(system_clock));
    BUFG feedback_buffer (.I(raw_feedback), .O(feedback));
    (* LOC = "MMCME2_ADV_X1Y%(region)d" *) MMCME2_BASE #(.CLKIN1_PERIOD(10.0), .DIVCLK_DIVIDE(1), .CLKFBOUT_MULT_F(8.0), .CLKOUT0_DIVIDE_F(2.0), .CLKOUT1_DIVIDE(4)) multiplier (
        .CLKIN1(%(clock)s), .CLKFBIN(feedback), .CLKFBOUT(raw_feedback), .CLKOUT0(frequency_ref), .CLKOUT1(memory_ref), .RST(switch1), .PWRDWN(1'b0));
    (* LOC = "PHASER_REF_X1Y%(region)d", DONT_TOUCH = "TRUE" *) PHASER_REF reference (.CLKIN(frequency_ref), .PWRDWN(1'b0), .RST(switch1), .LOCKED(locked));
"""
SITE = """    (* LOC = "PHASER_IN_PHY_X1Y%(site)d", DONT_TOUCH = "TRUE" *) PHASER_IN_PHY #(
        .REFCLK_PERIOD(2.5), .MEMREFCLK_PERIOD(5.0), .PHASEREFCLK_PERIOD(5.0), .OUTPUT_CLK_SRC("FREQ_REF"), .CLKOUT_DIV(4)
    ) phaser%(n)d (
        .FREQREFCLK(frequency_ref), .MEMREFCLK(memory_ref), .PHASEREFCLK(), .SYSCLK(system_clock), .BURSTPENDINGPHY(1'b0), .COUNTERLOADEN(1'b0),
        .COUNTERLOADVAL(6'b0), .COUNTERREADEN(1'b0), .ENCALIBPHY(2'b0), .FINEENABLE(1'b0), .FINEINC(1'b0), .RANKSELPHY(2'b0), .RST(switch1),
        .RSTDQSFIND(1'b0), .SYNCIN(1'b0), .RCLK(line[%(n)d]));
    (* LOC = "BUFR_X1Y%(site)d", DONT_TOUCH = "TRUE" *) BUFR #(.BUFR_DIVIDE("BYPASS"), .SIM_DEVICE("7SERIES")) buffer%(n)d (.I(line[%(n)d]), .O(regional[%(n)d]), .CE(1'b1), .CLR(1'b0));
    (* DONT_TOUCH = "TRUE" *) FDRE #(.INIT(1'b0)) sample%(n)d (.C(regional[%(n)d]), .D(switch0), .R(1'b0), .CE(1'b1), .Q(led[%(n)d]));
"""
CHANGES = {"source": ("OUTPUT_CLK_SRC.FREQ_REF", "OUTPUT_CLK_SRC.MEM_REF"), "divide": ("CLKOUT_DIV.4", "CLKOUT_DIV.2"),
           "recal": ("DQS_AUTO_RECAL.1'b1", None), "pattern": ("DQS_FIND_PATTERN[0]", None), "offset": ("SEL_CLK_OFFSET[2]", None)}
LINES = ("29_132", "28_132", "29_131", "28_131")  # the token that all routes from HCLK_CMT_PHASERIN_RCLKn share


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def place(region, token, offset=0):
    frame, bit = map(int, token.lstrip("!").split("_"))
    bit += offset
    return f"{(0x00401500, 0x00001500)[region] + frame:08x}_{bit // 32:03d}_{bit % 32:02d}"


def generate(region, folder, rows_path, comparison):
    rows = json.loads(rows_path.read_text())["rows"]["CMT_COLUMN"]
    routes = json.loads(comparison.read_text())["rows"]
    for n, common in enumerate(LINES):
        found = [set(row["tokens"]) for name, row in routes.items() if re.fullmatch(rf"HCLK_CMT_L\.HCLK_CMT_MUX_PHSR_PERFCLK\d\.HCLK_CMT_PHASERIN_RCLK{n}", name)]
        if len(found) != 4 or common not in set.intersection(*found):
            raise SystemExit(f"The comparison record does not have {common} in all four routes of line {n}")
    predictions = {}
    for case, (before, after) in CHANGES.items():
        wanted = {}
        for n in range(4):
            state = [{token.lstrip("!"): token[0] != "!" for token in rows[f"PHASER_IN_Y{n}.{name}"].split()} if name else {} for name in (before, after)]
            for token in state[0].keys() | state[1].keys():
                old, new = state[0].get(token, False), state[1].get(token, False)
                if old != new:
                    wanted[place(region, token)] = int(new)
        predictions[case] = dict(sorted(wanted.items()))
    for n, token in enumerate(LINES):
        predictions[f"line{n}"] = {place(region, token, 45 * 32): 0}
    folder.mkdir(parents=True)
    text = HEAD % {"region": region, "clock": ("osc", "system_clock")[region]}
    (folder / "probe.v").write_text(text + "".join(SITE % {"site": 4 * region + n, "n": n} for n in range(4)) + "endmodule\n")
    (folder / "predictions.json").write_text(json.dumps({"region": region, "rows_sha256": {path.name: digest(path) for path in (rows_path, comparison)}, "changes": predictions}, indent=1) + "\n")
    print(folder, {case: len(items) for case, items in predictions.items()}, digest(folder / "predictions.json"))


def check(folders, toolchain, part, output, wanted):
    covered, report, failed = {}, {}, []
    for folder in folders:
        plan = json.loads((folder / "predictions.json").read_text())
        base = read_stream(toolchain, part, folder / "round-base.bit")
        flat = lambda data: {(int(frame, 16), word, bit) for frame, word, bit in data if word != 50 or bit > 12}  # without the ECC
        base = flat(base)
        if flat(read_stream(toolchain, part, folder / "round-again.bit")) != base:
            raise SystemExit(f"{folder}: the reference did not come back")
        cases = {}
        for case, prediction in plan["changes"].items():
            now = flat(read_stream(toolchain, part, folder / f"round-{case}.bit"))
            delta = {f"{f:08x}_{w:03d}_{b:02d}": int((f, w, b) in now) for f, w, b in now ^ base}
            # Taking a route away also clears the switches after the enable bit. The settings must change nothing but the prediction.
            seen = delta if not case.startswith("line") else {key: value for key, value in delta.items() if key in {k for n in range(4) for k in plan["changes"][f"line{n}"]}}
            good = seen == prediction
            cases[case] = {"predicted": prediction, "as_predicted": good, "other_changes": {} if seen == delta else dict(sorted((k, v) for k, v in delta.items() if k not in seen)),
                           "bitstream_sha256": digest(folder / f"round-{case}.bit")}
            if good:
                for key in prediction:
                    covered.setdefault(key, []).append(f"{folder.name}/{case}")
            else:
                failed.append(f"{folder.name}/{case}")
                print("FAILED", folder.name, case, "missing", sorted(prediction.items() - seen.items()), "extra", sorted(seen.items() - prediction.items()))
        report[folder.name] = {"predictions_sha256": digest(folder / "predictions.json"), "probe_sha256": digest(folder / "probe.v"), "reference_bitstream_sha256": digest(folder / "round-base.bit"), "cases": cases}
    names = json.loads(wanted.read_text())
    print("failed", failed, "positions", len(covered), "asked", len(names), "without evidence", [name for name in names if name not in covered])
    record = {**TOOL, "scope": "PHASER_IN settings of all eight PHASER_IN_PHY sites of the XC7A35T and the enable bit of their four clock lines in each clock region, by changing one "
              "setting or one connection on fixed placement and routes. Vivado bitstreams only.",
              "note": "These positions have settings behind them, none is a fixed block-in-use bit. A first run predicted the SEL_CLK_OFFSET change from a wrong default (0, it is 5) and failed in that case; "
              "all other cases passed. The default was corrected and everything was generated, sealed and built again.", "status": "controlled-setting-pairs-verified" if not failed else "failed", "runs": report,
              "positions": {key: covered[key] for key in sorted(covered)}, "asked_positions": {name: name in covered for name in names},
              "controlled_frame_masks": compact_masks([(frame, int(word), int(bit)) for frame, word, bit in (key.split("_") for key in covered)]),
              "scripts_sha256": {name: digest(Path(__file__).with_name(name)) for name in ("phaser_site_flips.py", "phaser_site_flips.tcl")}}
    output.write_text(json.dumps(record, indent=1) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("generate")
    one.add_argument("region", type=int, choices=(0, 1))
    for name in ("folder", "rows", "comparison"):
        one.add_argument(name, type=Path)
    two = commands.add_parser("check")
    two.add_argument("output", type=Path)
    two.add_argument("asked", type=Path, help="JSON list of the positions that need evidence")
    two.add_argument("folders", type=Path, nargs="+")
    two.add_argument("--toolchain", type=Path, default=Path("tools/openxc7"))
    two.add_argument("--part-file", type=Path, default=Path("tools/openxc7/src/prjxray-db-upstream/artix7/xc7a35tcpg236-1/part.yaml"))
    args = parser.parse_args()
    if args.command == "generate":
        generate(args.region, args.folder, args.rows, args.comparison)
    else:
        check(args.folders, args.toolchain, args.part_file, args.output, args.asked)


if __name__ == "__main__":
    main()
