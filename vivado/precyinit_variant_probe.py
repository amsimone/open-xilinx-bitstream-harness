#!/usr/bin/env python3
"""Write a CARRY4 probe for the carry-chain initial value (PRECYINIT) of every listed slice, placed by LOC attributes.

Every slice has a CARRY4 whose S and DI come from a LUT6_2 at each letter and whose O outputs are registered in
AFF to DFF. Only the carry input differs between variants:
  c0   CYINIT is constant 0          c1   CYINIT is constant 1
  ax   CYINIT comes from a flip-flop of a neighbouring slice through the AX input
  cin  CI comes from CO[3] of the slice directly below in the same column (CYINIT 0 where there is none)
Usage: precyinit_variant_probe.py <variant> <sites file> <file to write the slices that use the variant's input>
"""
import re
import sys
variant, sites, used_path = sys.argv[1], open(sys.argv[2]).read().split(), sys.argv[3]
n = len(sites)
index = {site: k for k, site in enumerate(sites)}
out = [f"// PRECYINIT probe, variant {variant}, {n} slices.",
       "module precyinit_probe(input wire clk, input wire switch0, output wire led);",
       f"    wire [{4 * n - 1}:0] q, o, s, di, co3;"]
used = []
for k, site in enumerate(sites):
    x, y = map(int, re.match(r"SLICE_X(\d+)Y(\d+)", site).groups())
    for i, letter in enumerate("ABCD"):
        bit = 4 * k + i
        near = lambda d: 4 * ((k + d) % n) + (i + d) % 4
        out.append(f'    (* DONT_TOUCH = "TRUE" *) LUT6_2 '
                   f"#(.INIT(64'h6666666688888888)) l{bit} (.I0(q[{near(1)}]), .I1(q[{near(n - 1)}]), .I2(1'b0), "
                   f".I3(1'b0), .I4(1'b0), .I5(1'b1), .O6(s[{bit}]), .O5(di[{bit}]));")
        out.append(f'    (* DONT_TOUCH = "TRUE", LOC = "{site}", BEL = "{letter}FF" *) FDRE f{bit} '
                   f"(.C(clk), .CE(1'b1), .R(1'b0), .D(o[{bit}] ^ 1'b0), .Q(q[{bit}]));")
    below = f"SLICE_X{x}Y{y - 1}"
    if variant == "cin" and below in index:
        carry_in = f".CI(co3[{index[below]}]), .CYINIT(1'b0)"
        used.append(site)
    elif variant == "ax":
        carry_in = f".CI(1'b0), .CYINIT(q[{4 * ((k + 2) % n) + 1}])"
        used.append(site)
    elif variant == "c1":
        carry_in = ".CI(1'b0), .CYINIT(1'b1)"
        used.append(site)
    else:
        carry_in = ".CI(1'b0), .CYINIT(1'b0)"
    out.append(f'    wire [3:0] co{k};\n    assign co3[{k}] = co{k}[3];')
    out.append(f'    (* DONT_TOUCH = "TRUE", LOC = "{site}" *) CARRY4 c{k} ({carry_in}, .DI(di[{4 * k + 3}:{4 * k}]), '
               f".S(s[{4 * k + 3}:{4 * k}]), .O(o[{4 * k + 3}:{4 * k}]), .CO(co{k}));")
out += ["    assign led = q[0] ^ switch0;", "endmodule", ""]
open(used_path, "w").write("".join(f"c {site}\n" for site in used))
print("\n".join(out))
