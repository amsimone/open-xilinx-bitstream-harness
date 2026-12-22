#!/usr/bin/env python3
"""Write a CARRY4 probe with one instance per slice of a quarter of the part.

variant o5: DI[i] comes from the O5 output of a LUT6_2 whose O6 drives S[i], so the CY0 mux selects O5.
variant ax: DI[i] comes from a flip-flop through the slice bypass input, and S[i] is a LUT6 of six inputs.
Every CARRY4 output O is registered, and the registers feed the LUTs of other slices.
"""
import sys
variant, n = sys.argv[1], int(sys.argv[2])
lines = [f"// CARRY4 probe, variant {variant}, {n} slices.",
         "module carry_probe(input wire clk, input wire switch0, output wire led);",
         f"    localparam N = {n};",
         "    (* DONT_TOUCH = \"TRUE\" *) reg [4*N-1:0] q;",
         "    (* DONT_TOUCH = \"TRUE\" *) reg [4*N-1:0] d;" if variant == "ax" else "",
         "    wire [4*N-1:0] o;",
         "    genvar k, i;",
         "    generate for (k = 0; k < N; k = k + 1) begin : s",
         "        wire [3:0] sel, di;",
         "        for (i = 0; i < 4; i = i + 1) begin : l"]
# Inputs come from the registers of neighbouring slices (the sites are ordered by column, then row), so routing stays local.
src = lambda j: f"q[(4*(k+N+{j - 2}) + (i+{j}) % 4) % (4*N)]"
if variant == "o5":
    lines.append("            (* DONT_TOUCH = \"TRUE\" *) LUT6_2 #(.INIT(64'h6996966996696996_E8E8E8E8E8E8E8E8)) lut ("
                 + ", ".join(f".I{j}({src(j)})" for j in range(5)) + ", .I5(1'b1), .O6(sel[i]), .O5(di[i]));")
else:
    lines.append("            (* DONT_TOUCH = \"TRUE\" *) LUT6 #(.INIT(64'h6996966996696996)) lut ("
                 + ", ".join(f".I{j}({src(j)})" for j in range(6)) + ", .O(sel[i]));")
    lines.append("            assign di[i] = d[4*k+i];")
lines += ["        end",
          "        (* DONT_TOUCH = \"TRUE\" *) CARRY4 unit (.CI(1'b0), .CYINIT(1'b0), .DI(di), .S(sel), .O(o[4*k+3:4*k]), .CO());",
          "    end endgenerate",
          "    always @(posedge clk) begin",
          "        q <= o ^ {4*N{switch0}};"]
if variant == "ax":
    lines.append("        d <= {q[4*N-2:0], q[4*N-1]};")
lines += ["    end", "    assign led = q[0];", "endmodule", ""]
print("\n".join(l for l in lines if l))
