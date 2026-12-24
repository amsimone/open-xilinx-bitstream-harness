#!/usr/bin/env python3
"""Test an MMCM and a PLL of a Basys 3: frequency, duty cycle and phase of every output, and the register port.

design <folder>                     the circuit with the settings of variant 0, for build_clock_bench.tcl
settings <folder> <n>               settings.json and settings.tcl with n random variants
predict <settings> <predictions>    frequency, duty cycle and overlap of all pairs of outputs, from the documentation

The outputs are counted against the 100 MHz clock. The internal configuration clock, which has no relation to them, samples all of
them at once. The share of samples with an output high is its duty cycle, and the share with two of them high gives their phase.
"""

import argparse
from itertools import combinations
import json
from math import ceil, floor, gcd
from pathlib import Path
import random

OUTPUTS = {"mmcm": [f"CLKOUT{i}" for i in range(7)], "pll": [f"CLKOUT{i}" for i in range(6)]}
NAMES = [("mmcm", o) for o in OUTPUTS["mmcm"]] + [("pll", o) for o in OUTPUTS["pll"]]
PAIRS = [(a, b) for a, b in combinations(range(len(NAMES)), 2) if NAMES[a][0] == NAMES[b][0]]
KIND = {"mmcm": "MMCME2_ADV", "pll": "PLLE2_ADV"}
LIMIT = {"mmcm": (600, 1200), "pll": (800, 1600)}  # VCO range in MHz of speed grade 1
FASTEST = 250


def settings_of(which, r, base=False):
    low, high = LIMIT[which]
    big = which == "mmcm"
    while True:
        divide = 1 if base else r.choice([1, 1, 2, 3, 4, 5])
        turns = 8 if base and big else 12 if base else r.randrange(2 * 8, 64 * 8) / 8 if big and r.random() < 0.5 else r.randrange(2, 65)
        vco = 100 / divide * turns
        if low <= vco <= high:
            break
    s = {"CLKFBOUT_MULT_F" if big else "CLKFBOUT_MULT": float(turns) if big else turns, "DIVCLK_DIVIDE": divide, "BANDWIDTH": "OPTIMIZED" if base else r.choice(["OPTIMIZED", "HIGH", "LOW"])}
    least = ceil(vco / FASTEST)
    fine = r.choice([None, 1, 2, 3, 5]) if big and not base else None
    for i in range(len(OUTPUTS[which])):
        value = least if base else r.choice([r.randrange(least, 17), r.randrange(least, 65), r.randrange(least, 129)])
        if big and i == 0 and not base and r.random() < 0.6:
            value = r.randrange(least * 8, 60 * 8) / 8
        whole = value == int(value)
        s[f"CLKOUT{i}_DIVIDE{'_F' if big and i == 0 else ''}"] = float(value) if big and i == 0 else value
        duty = r.randrange(max(1, 2 * int(value) - 126), min(127, 2 * int(value))) / 2 / value if whole and value > 1 and not base and r.random() < 0.6 else 0.5
        s[f"CLKOUT{i}_DUTY_CYCLE"] = round(duty, 3)
        # Steps of an eighth of a VCO period, at most 63 periods.
        s[f"CLKOUT{i}_PHASE"] = 0.0 if base or r.random() < 0.3 else round(r.randrange(0, min(int(value) * 8, 504)) * 45 / value, 3)
        if big and i != 0:
            s[f"CLKOUT{i}_USE_FINE_PS"] = "TRUE" if i == fine else "FALSE"
            if i == fine:
                s[f"CLKOUT{i}_DUTY_CYCLE"] = 0.5
                s[f"CLKOUT{i}_PHASE"] = round(r.randrange(0, min(int(value), 63) * 56) * 360 / 56 / value, 3)
    if big:
        s["CLKOUT4_CASCADE"] = "TRUE" if not base and fine is None and r.random() < 0.4 and s["CLKOUT6_DIVIDE"] * s["CLKOUT4_DIVIDE"] < 4000 else "FALSE"
        if s["CLKOUT4_CASCADE"] == "TRUE":
            s["CLKOUT4_PHASE"], s["CLKOUT6_PHASE"], s["CLKOUT4_DUTY_CYCLE"], s["CLKOUT6_DUTY_CYCLE"] = 0.0, 0.0, 0.5, 0.5
    return s


def literal(value):
    return f'"{value}"' if isinstance(value, str) else str(value)


def design(folder, settings):
    folder.mkdir(parents=True, exist_ok=True)
    n, body = len(NAMES), []
    for which in OUTPUTS:
        big, start = which == "mmcm", 0 if which == "mmcm" else len(OUTPUTS["mmcm"])
        parameters = ", ".join(f".{k}({literal(v)})" for k, v in settings[which].items())
        outs = ", ".join(f".{o}(raw[{start + i}])" for i, o in enumerate(OUTPUTS[which]))
        extra = ", .CLKFBOUTB(), .CLKOUT0B(), .CLKOUT1B(), .CLKOUT2B(), .CLKOUT3B(), .CLKINSTOPPED(), .CLKFBSTOPPED(), .PSCLK(clock), .PSEN(1'b0), .PSINCDEC(1'b0), .PSDONE()" if big else ""
        port = 0 if big else 1
        body.append(f"""    wire {which}_feedback;
    (* DONT_TOUCH = "TRUE" *) {KIND[which]} #(.CLKIN1_PERIOD(10.0), .COMPENSATION("INTERNAL"), {parameters}) {which} ({outs}, .CLKFBOUT({which}_feedback), .CLKFBIN({which}_feedback), .CLKIN1(clock), .CLKIN2(1'b0),
        .CLKINSEL(1'b1), .LOCKED(locked[{port}]), .PWRDWN(1'b0), .RST(reset[{port}]), .DADDR(address), .DI(value), .DCLK(clock), .DEN(enable[{port}]), .DWE(write), .DO(answer{port}), .DRDY(ready[{port}]){extra});""")
    joint = "\n".join(f"        if (seen[{a}] & seen[{b}]) both[{24 * k} +: 24] <= both[{24 * k} +: 24] + 1;" for k, (a, b) in enumerate(PAIRS))
    results = 24 * len(PAIRS) + 48 * n
    size = (results + 56 + 7) // 8 * 8
    (folder / "bench.v").write_text(f"""module bench (input wire clk, output wire led);
    localparam N = {n}, W = {size};
    wire pad, clock; IBUF pad_buffer (.I(clk), .O(pad)); BUFG clock_buffer (.I(pad), .O(clock));
    wire [N-1:0] raw, out; wire [1:0] locked, ready; wire [15:0] answer0, answer1;
    reg [1:0] reset = 0, enable = 0; reg write = 0; reg [6:0] address = 0; reg [15:0] value = 0, answer = 0;
{chr(10).join(body)}
    genvar g; generate for (g = 0; g < N; g = g + 1) begin : outputs BUFG buffer (.I(raw[g]), .O(out[g])); end endgenerate

    // {{marker, control}} from the JTAG register: bit 0 start, 1-2 port enables, 3 write, 4-10 address, 11-26 value, 27-28 resets.
    wire capture, drck, sel, shift, tdi, update; reg [W-1:0] chain = 0; wire [W-1:0] all;
    BSCANE2 #(.JTAG_CHAIN(1)) port (.CAPTURE(capture), .DRCK(drck), .RESET(), .RUNTEST(), .SEL(sel), .SHIFT(shift), .TCK(), .TDI(tdi), .TMS(), .UPDATE(update), .TDO(chain[0]));
    always @(posedge drck) chain <= shift ? {{tdi, chain[W-1:1]}} : all;
    (* ASYNC_REG = "TRUE" *) reg [2:0] updated = 0; reg start = 0;
    always @(posedge clock) begin
        updated <= {{updated[1:0], update & sel}};
        enable <= 0; start <= 0;
        if (updated[1] & ~updated[2] & chain[W-1 -: 8] == 8'hC3) begin
            start <= chain[0]; enable <= chain[2:1]; write <= chain[3]; address <= chain[10:4]; value <= chain[26:11]; reset <= chain[28:27];
        end
        if (ready[0]) answer <= answer0;
        if (ready[1]) answer <= answer1;
    end

    // Clear, wait, open the gate for 2^17 cycles.
    reg [18:0] timer = 0; reg gate = 0, clear = 0, busy = 0;
    always @(posedge clock) begin
        if (start) begin busy <= 1; timer <= 0; end
        else if (busy) begin timer <= timer + 1; clear <= timer < 4000; if (timer == 8000) gate <= 1; if (timer == 8000 + 131072) gate <= 0; if (timer == 200000) busy <= 0; end
    end
    wire [24*N-1:0] ticks;
    generate for (g = 0; g < N; g = g + 1) begin : counters
        (* ASYNC_REG = "TRUE" *) reg [2:0] on = 0, zero = 0; reg [23:0] count = 0;
        always @(posedge out[g]) begin on <= {{on[1:0], gate}}; zero <= {{zero[1:0], clear}}; if (zero[2]) count <= 0; else if (on[2]) count <= count + 1; end
        assign ticks[24*g +: 24] = count;
    end endgenerate

    wire free, sampler; STARTUPE2 startup (.CFGMCLK(free), .CLK(1'b0), .GSR(1'b0), .GTS(1'b0), .KEYCLEARB(1'b1), .PACK(1'b0), .USRCCLKO(1'b0), .USRCCLKTS(1'b1), .USRDONEO(1'b1), .USRDONETS(1'b1));
    BUFG sampler_buffer (.I(free), .O(sampler));
    (* ASYNC_REG = "TRUE" *) reg [N-1:0] first = 0, second = 0; reg [N-1:0] seen = 0; (* ASYNC_REG = "TRUE" *) reg [2:0] again = 0; reg [21:0] samples = 0; reg done = 0;
    reg [24*N-1:0] high = 0; reg [{24 * len(PAIRS)}-1:0] both = 0; integer i;
    always @(posedge sampler) begin
        first <= out; second <= first; seen <= second; again <= {{again[1:0], clear}};
        if (again[2]) begin samples <= 0; done <= 0; high <= 0; both <= 0; end
        else if (samples[21]) done <= 1;
        else begin
        samples <= samples + 1;
        for (i = 0; i < N; i = i + 1) if (seen[i]) high[24*i +: 24] <= high[24*i +: 24] + 1;
{joint}
        end
    end
    assign all = {{8'hC3, 3'b0, busy, done, locked, 1'b0, answer, {{(W-{results + 32}){{1'b0}}}}, both, high, ticks}};
    assign led = locked[0];
endmodule
""")
    (folder / "bench.xdc").write_text("\n".join(["set_property -dict {PACKAGE_PIN W5 IOSTANDARD LVCMOS33} [get_ports clk]", "set_property -dict {PACKAGE_PIN U16 IOSTANDARD LVCMOS33} [get_ports led]", "create_clock -period 10 [get_ports clk]",
        "create_clock -period 30 [get_pins port/DRCK]", "create_clock -period 12 [get_pins startup/CFGMCLK]",
        "set_clock_groups -asynchronous -group clk -group [get_clocks -of_objects [get_pins port/DRCK]] -group [get_clocks -of_objects [get_pins startup/CFGMCLK]] " + " ".join(f"-group [get_clocks -of_objects [get_pins {w}/{o}]]" for w, o in NAMES),
        "set_property CFGBVS VCCO [current_design]", "set_property CONFIG_VOLTAGE 3.3 [current_design]"]) + "\n")
    (folder / "layout.json").write_text(json.dumps({"width": size, "results": results}) + "\n")


def wave(settings, which, output):
    """(period, high time, start) of an output in VCO periods. A fractional divider has edges at eighths."""
    index = int(output[-1])
    divide = settings.get(f"{output}_DIVIDE_F", settings.get(f"{output}_DIVIDE"))
    if index == 4 and settings.get("CLKOUT4_CASCADE") == "TRUE":
        divide *= settings["CLKOUT6_DIVIDE"]
    fine = settings.get(f"{output}_USE_FINE_PS") == "TRUE"
    shift = settings[f"{output}_PHASE"] / 360 * divide
    shift = round(shift * 56) / 56 if fine else floor(shift * 8 + 0.5) / 8
    duty = settings[f"{output}_DUTY_CYCLE"]
    high = 0.5 if divide == 1 else divide / 2 if divide % 1 else min(max(floor(2 * divide * duty + 0.5) / 2, 0.5), divide - 0.5)
    return divide, high, shift


def overlap(a, b):
    """Share of the time in which both waves are high."""
    grid = 448  # an eighth and a 56th of a VCO period both fit, and so do halves of eighths
    a, b = ([round(x * grid) for x in w] for w in (a, b))
    common = gcd(a[0], b[0])
    # The offset between rising edges takes every value that is a multiple of the common step, with the same weight.
    total, steps = 0, a[0] // common
    for k in range(steps):
        offset = (b[2] - a[2] + k * b[0]) % a[0]
        for lap in (offset, offset - a[0]) if b[1] <= a[0] else [offset + m * a[0] for m in range(-(b[1] // a[0]) - 2, 2)]:
            total += max(0, min(a[1], lap + b[1]) - max(0, lap))
    return total / steps / b[0]


def predictions(settings):
    result = {}
    for which in OUTPUTS:
        s = settings[which]
        vco = 100 / s["DIVCLK_DIVIDE"] * s.get("CLKFBOUT_MULT_F", s.get("CLKFBOUT_MULT"))
        waves = {o: wave(s, which, o) for o in OUTPUTS[which]}
        for o, w in waves.items():
            result[f"{which}.{o}"] = {"MHz": vco / w[0], "duty": w[1] / w[0], "vco": vco}
        for a, b in combinations(OUTPUTS[which], 2):
            big, small = sorted((waves[a], waves[b]), key=lambda w: -w[0])
            result[f"{which}.{a}.{b}"] = {"overlap": overlap(big, small)}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("design", "settings", "predict"))
    parser.add_argument("paths", type=Path, nargs="+")
    parser.add_argument("--count", type=int, default=24)
    parser.add_argument("--seed", default="clocks-1")
    args = parser.parse_args()
    r = random.Random(args.seed)
    if args.action == "design":
        design(args.paths[0], {which: settings_of(which, r, True) for which in OUTPUTS})
    elif args.action == "settings":
        args.paths[0].mkdir(parents=True, exist_ok=True)
        chosen = [{which: settings_of(which, r, i == 0) for which in OUTPUTS} for i in range(args.count)]
        (args.paths[0] / "settings.json").write_text(json.dumps(chosen, indent=1) + "\n")
        (args.paths[0] / "settings.tcl").write_text("".join(f"set settings({i}) {{{' '.join(f'{w} {k} {v}' for w, s in one.items() for k, v in s.items())}}}\n" for i, one in enumerate(chosen)))
    else:
        args.paths[1].write_text(json.dumps([predictions(s) for s in json.loads(args.paths[0].read_text())], indent=1) + "\n")


if __name__ == "__main__":
    main()
