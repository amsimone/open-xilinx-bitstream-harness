#!/usr/bin/env python3
"""Generate the calibration designs for fields that no database row describes (probe.v for primitive_probe.tcl).

fifo-*: all 20 IN_FIFO and 20 OUT_FIFO sites, one setting changed at a time.   bufg-*: BUFGs fed by their neighbor.
bufhce-*: BUFHCEs clocked from the fabric.   startup-*: STARTUPE2 pins.   cmt-*: MMCM and PLL connections.
"""

import json
from pathlib import Path
import sys

HEAD = """module probe(input wire clk, input wire data, output wire led);
    wire clock;
    BUFG global_clock (.I(clk), .O(clock));
    (* DONT_TOUCH = "TRUE" *) reg [63:0] state = 0;
    always @(posedge clock) state <= {state[62:0], data};
"""
KEEP = '(* DONT_TOUCH = "TRUE"'
IN_SETTINGS = {"base": {}, "array": {"ARRAY_MODE": '"ARRAY_MODE_4_X_4"'}, "empty": {"ALMOST_EMPTY_VALUE": 2}, "full": {"ALMOST_FULL_VALUE": 2},
               "sync": {"SYNCHRONOUS_MODE": '"TRUE"'}}
OUT_SETTINGS = {**IN_SETTINGS, "disable": {"OUTPUT_DISABLE": '"TRUE"'}}
SITES = [f"X{x}Y{y}" for x, count in ((0, 12), (1, 8)) for y in range(count)]


def fifo(kind, site, settings):
    parameters = ", ".join(f".{key}({value})" for key, value in settings.items())
    return (f'    {KEEP}, LOC = "{kind}_{site}" *) {kind} #({parameters}) {kind.lower()}_{site} '
            "(.RDCLK(clock), .WRCLK(clock), .RDEN(state[0]), .WREN(state[1]), .RESET(state[2]));")


def fifos(choices):
    """choices maps (kind, site) to a settings name."""
    return "\n".join(fifo(kind, site, (IN_SETTINGS if kind == "IN_FIFO" else OUT_SETTINGS)[name]) for (kind, site), name in choices.items())


def designs():
    result = {"fifo-none": ("", {})}
    for kind, table in (("IN_FIFO", IN_SETTINGS), ("OUT_FIFO", OUT_SETTINGS)):
        for name in table:
            choices = {(kind, site): name for site in SITES}
            result[f"fifo-{kind}-{name}"] = (fifos(choices), {f"{k}_{s}": n for (k, s), n in choices.items()})
    # BUFG i+1 takes BUFG i in the chained set, otherwise a register. Every index has its own on/off pattern.
    for bit in range(5):
        for polarity in (0, 1):
            chained = [i for i in range(31) if (i >> bit & 1) != polarity and i % 16 != 15 and i >= 1]
            body = ["    wire [31:0] chain;"]
            for i in range(1, 32):
                source = f"chain[{i - 1}]" if i - 1 in chained else f"state[{i}]"
                body.append(f'    {KEEP}, LOC = "BUFGCTRL_X0Y{i}" *) BUFG buffer_{i} (.I({source}), .O(chain[{i}]));')
                body.append(f'    {KEEP} *) FDRE load_{i} (.C(chain[{i}]), .CE(1\'b1), .R(1\'b0), .D(data));')
            result[f"bufg-{bit}{polarity}"] = ("\n".join(body), {"chained": chained})
    for index, sites in enumerate((("X0Y0", "X0Y1", "X1Y0", "X1Y1"), ("X0Y12", "X0Y20", "X1Y12", "X1Y20"), ("X0Y24", "X0Y26", "X1Y25", "X1Y27"),
                                   ("X0Y36", "X0Y37", "X0Y38", "X0Y39"), ("X1Y48", "X1Y49", "X1Y50", "X1Y51"), ("X0Y11", "X0Y5"), ("X1Y11", "X1Y5"))):
        body = []
        for i, site in enumerate(sites):
            body.append(f'    wire row_{i}; {KEEP}, LOC = "BUFHCE_{site}" *) BUFHCE buffer_{i} (.I(state[{8 * i + 5}]), .CE(1\'b1), .O(row_{i}));')
            body.append(f'    {KEEP} *) FDRE load_{i} (.C(row_{i}), .CE(1\'b1), .R(1\'b0), .D(data));')
        result[f"bufhce-{index}"] = ("\n".join(body), {"sites": sites})
    tied = {"CLK": "1'b0", "GSR": "1'b0", "GTS": "1'b0", "KEYCLEARB": "1'b1", "PACK": "1'b0", "USRCCLKO": "1'b0", "USRCCLKTS": "1'b1",
            "USRDONEO": "1'b1", "USRDONETS": "1'b1"}
    for name, change in {"gsr": {"GSR": "state[3]"}, "gts": {"GTS": "state[4]"}, "both": {"GSR": "state[3]", "GTS": "state[4]"},
                         "others": {k: "state[5]" for k in ("KEYCLEARB", "PACK", "USRDONEO", "USRDONETS")}, "gsr-high": {"GSR": "1'b1"}, "gts-high": {"GTS": "1'b1"}}.items():
        pins = ", ".join(f".{key}({value})" for key, value in (tied | change).items())
        result[f"startup-{name}"] = (f"    {KEEP} *) STARTUPE2 target ({pins});", change)
    for kind, limit in (("MMCME2_ADV", '.CLKFBOUT_MULT_F(10.0)'), ("PLLE2_ADV", '.CLKFBOUT_MULT(10)')):
        full = {"CLKIN1": "clock", "CLKIN2": "clock", "CLKINSEL": "state[1]", "CLKFBIN": "feedback", "DCLK": "clock", "DEN": "state[2]", "RST": "state[3]", "PWRDWN": "state[4]"}
        for name, change in {"all": {}, "nodclk": {"DCLK": "1'b0"}, "noclkin2": {"CLKIN2": "1'b0", "CLKINSEL": "1'b1"}, "selclock": {"CLKINSEL": "clock"},
                             "fbglobal": {"CLKFBIN": "clock"}, "minimal": {"CLKIN2": "1'b0", "CLKINSEL": "1'b1", "DCLK": "1'b0", "DEN": "1'b0", "RST": "1'b0", "PWRDWN": "1'b0"}}.items():
            pins = ", ".join(f".{key}({value})" for key, value in (full | change).items())
            result[f"cmt-{kind[:4]}-{name}"] = (f"    wire feedback; {KEEP} *) {kind} #({limit}, .CLKIN1_PERIOD(10.0), .CLKIN2_PERIOD(10.0)) target (.CLKFBOUT(feedback), {pins});", change)
    return result


def main():
    run = Path(sys.argv[1])
    run.mkdir()
    for name, (body, meaning) in designs().items():
        (run / name).mkdir()
        (run / name / "probe.v").write_text(f"{HEAD}{body}\n    assign led = state[63];\nendmodule\n")
        (run / name / "choices.json").write_text(json.dumps(meaning, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
