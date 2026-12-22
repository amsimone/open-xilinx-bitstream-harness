#!/usr/bin/env python3
"""Write a probe with the four 5FF flip-flops of every listed slice in use, placed by LOC and BEL attributes.

variant o5: each 5FF takes D from the LUT5 at the same letter (A5LUT to D5LUT), so its D mux selects O5 (IN_A).
variant ax: each 5FF takes D from a flip-flop of a neighbouring slice through the bypass input (IN_B).
Usage: ff5_variant_probe.py <variant> <sites file, one slice per line>
"""
import sys
variant, sites = sys.argv[1], open(sys.argv[2]).read().split()
n = len(sites)
out = [f"// 5FF probe, variant {variant}, {n} slices.",
       "module ff5_probe(input wire clk, input wire switch0, output wire led);",
       f"    wire [{4 * n - 1}:0] q;"]
for k, site in enumerate(sites):
    for i, letter in enumerate("ABCD"):
        bit = 4 * k + i
        near = lambda d: 4 * ((k + d) % n) + (i + d) % 4
        if variant == "o5":
            out.append(f'    (* DONT_TOUCH = "TRUE", LOC = "{site}", BEL = "{letter}5LUT" *) LUT5 #(.INIT(32\'h96696996)) '
                       f"l{bit} (.I0(q[{near(1)}]), .I1(q[{near(n - 1)}]), .I2(switch0), .I3(1'b0), .I4(1'b0), .O(d{bit}));")
            out.insert(3, f"    wire d{bit};")
            source = f"d{bit}"
        else:
            source = f"q[{near(1)}]"
        out.append(f'    (* DONT_TOUCH = "TRUE", LOC = "{site}", BEL = "{letter}5FF" *) FDRE f{bit} '
                   f"(.C(clk), .CE(1'b1), .R(1'b0), .D({source}), .Q(q[{bit}]));")
out += ["    assign led = q[0];", "endmodule", ""]
print("\n".join(out))
