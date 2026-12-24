#!/usr/bin/env python3
"""Write the wire delay instrument for the Basys 3: ring oscillators that differ only in the route of one net each.

Oscillator i is a NAND and four buffers. The net loop[i], from the last buffer back to the NAND, is the wire under test, so a
change of its route by d changes the period by 2 d. One oscillator runs at a time, and its pulses are counted for 2^19 cycles
of the 100 MHz clock. USER1 of the JTAG port reads all counts.
"""

import argparse
from pathlib import Path

COLUMNS, ROWS = (4, 12, 30, 40), range(8, 88, 10)
STEPS = ((0, 2), (2, 0), (0, 4), (2, 3))


def places():
    """Slices of the NAND and of the last buffer for every oscillator."""
    return [((x, y), (x + dx, y + dy)) for number, (x, y) in enumerate((x, y) for x in COLUMNS for y in ROWS) for dx, dy in [STEPS[number % 4]]]


def instrument_source(count, wires, body):
    """The oscillators in body with the counter and the JTAG port. They drive tap[i] and obey on[i]."""
    return f"""module instrument (input wire clk, output wire [15:0] led);
    localparam N = {count};
    wire pad, clock, pulse, pulse_raw;
    IBUF pad_buffer (.I(clk), .O(pad));
    BUFG clock_buffer (.I(pad), .O(clock));
{wires}
    reg [N-1:0] on = 0;
{chr(10).join(body)}
    assign pulse_raw = |tap;
    BUFG pulse_buffer (.I(pulse_raw), .O(pulse));

    // Settle, count for 2^19 cycles, settle, store, clear.
    reg [20:0] timer = 0; reg [5:0] which = 0; reg gate = 0, clear = 1; reg [7:0] sweeps = 0;
    (* ASYNC_REG = "TRUE" *) reg [1:0] gate_sync = 0;
    reg [23:0] count = 0; reg [23:0] result [0:N-1];
    always @(posedge pulse or posedge clear) if (clear) begin gate_sync <= 0; count <= 0; end
        else begin gate_sync <= {{gate_sync[0], gate}}; if (gate_sync[1]) count <= count + 1; end
    always @(posedge clock) begin
        timer <= timer + 1;
        if (timer == 0) begin clear <= 0; on <= {{{{(N-1){{1'b0}}}}, 1'b1}} << which; end
        if (timer == 21'd4096) gate <= 1;
        if (timer == 21'd4096 + 21'd524288) gate <= 0;
        if (timer == 21'd532480) on <= 0;
        if (timer == 21'd533504) result[which[4:0]] <= count;
        if (timer == 21'd533510) begin clear <= 1; end
        if (timer == 21'd533600) begin timer <= 0; which <= which == N-1 ? 0 : which + 1; if (which == N-1) sweeps <= sweeps + 1; end
    end

    // {{marker, sweeps, results}}, lowest bit first.
    localparam W = 24*N + 16;
    wire capture, drck, sel, shift, tdi, update; reg [W-1:0] chain; wire [W-1:0] all;
    assign all[W-1 -: 16] = {{8'hA5, sweeps}};
    genvar g; generate for (g = 0; g < N; g = g + 1) begin : pack assign all[24*g +: 24] = result[g]; end endgenerate
    BSCANE2 #(.JTAG_CHAIN(1)) port (.CAPTURE(capture), .DRCK(drck), .RESET(), .RUNTEST(), .SEL(sel), .SHIFT(shift), .TCK(), .TDI(tdi), .TMS(), .UPDATE(update), .TDO(chain[0]));
    always @(posedge drck) chain <= shift ? {{tdi, chain[W-1:1]}} : all;
    assign led = {{sweeps, 3'b0, which[4:0]}};
endmodule
"""


def constraints(loops):
    leds = "U16 E19 U19 V19 W18 U15 U14 V14 V13 V3 W3 U3 P3 N3 P1 L1".split()
    pins = [f"set_property -dict {{PACKAGE_PIN {pin} IOSTANDARD LVCMOS33}} [get_ports {{led[{i}]}}]" for i, pin in enumerate(leds)]
    return "\n".join(["set_property -dict {PACKAGE_PIN W5 IOSTANDARD LVCMOS33} [get_ports clk]", "create_clock -period 10 [get_ports clk]", *pins,
        "create_clock -period 3 [get_pins pulse_buffer/O]", "create_clock -period 30 [get_pins port/DRCK]", "set_clock_groups -asynchronous -group clk -group [get_clocks -of_objects [get_pins pulse_buffer/O]] -group [get_clocks -of_objects [get_pins port/DRCK]]",
        "set_property ALLOW_COMBINATORIAL_LOOPS TRUE [get_nets {" + loops + "}]", "set_property CFGBVS VCCO [current_design]", "set_property CONFIG_VOLTAGE 3.3 [current_design]"]) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    args.folder.mkdir()
    count, body, pins = len(places()), [], []
    lut = lambda name, kind, site, bel, init, ports: body.append(f'    (* DONT_TOUCH = "TRUE", LOC = "SLICE_X{site[0]}Y{site[1]}", BEL = "{bel}6LUT", LOCK_PINS = "{"I0:A1" if kind == "LUT1" else "I0:A1, I1:A6"}" *) {kind} #(.INIT({init})) {name} (.O({ports[0]}), {", ".join(f".I{i}({p})" for i, p in enumerate(ports[1:]))});')
    for i, (first, last) in enumerate(places()):
        lut(f"nand_{i}", "LUT2", first, "A", "4'h7", [f"stage[{4 * i}]", f"loop[{i}]", f"on[{i}]"])
        for k, bel in ((1, "B"), (2, "C")):
            lut(f"buffer_{i}_{k}", "LUT1", first, bel, "2'h2", [f"stage[{4 * i + k}]", f"stage[{4 * i + k - 1}]"])
        lut(f"buffer_{i}_3", "LUT1", last, "B", "2'h2", [f"stage[{4 * i + 3}]", f"stage[{4 * i + 2}]"])
        lut(f"buffer_{i}_4", "LUT1", last, "A", "2'h2", [f"loop[{i}]", f"stage[{4 * i + 3}]"])
        # Low while the oscillator is off.
        lut(f"tap_{i}", "LUT1", first, "D", "2'h1", [f"tap[{i}]", f"stage[{4 * i}]"])
    wires = '    (* DONT_TOUCH = "TRUE" *) wire [N-1:0] loop, tap;\n    (* DONT_TOUCH = "TRUE" *) wire [4*N-1:0] stage;'
    (args.folder / "instrument.v").write_text(instrument_source(count, wires, body))
    (args.folder / "instrument.xdc").write_text(constraints("loop[*]"))


if __name__ == "__main__":
    main()
