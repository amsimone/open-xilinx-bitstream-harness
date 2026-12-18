// UltraScale+ LUT probe fixture. No top-level ports, so no package pins are driven.
// CFGMCLK from STARTUPE3 clocks a 6-bit counter that feeds one LUT6, whose output feeds one register.
// vivado/us_lut_probe.tcl places the LUT and register in one slice and rewrites the LUT INIT after routing.
module top ();
  wire cfgmclk;
  wire clk;
  STARTUPE3 startup (
    .CFGMCLK(cfgmclk), .GSR(1'b0), .GTS(1'b0), .KEYCLEARB(1'b1),
    .PACK(1'b0), .USRCCLKO(1'b0), .USRCCLKTS(1'b1),
    .USRDONEO(1'b1), .USRDONETS(1'b1), .FCSBO(1'b1), .FCSBTS(1'b1),
    .DO(4'b0000), .DTS(4'b1111));
  BUFG bufg (.I(cfgmclk), .O(clk));
  (* DONT_TOUCH = "TRUE" *) reg [5:0] count = 6'h15;
  always @(posedge clk) count <= count + 6'd1;
  wire o;
  (* DONT_TOUCH = "TRUE" *) LUT6 #(.INIT(64'h6996966996696996)) probe_lut (
    .I0(count[0]), .I1(count[1]), .I2(count[2]), .I3(count[3]), .I4(count[4]), .I5(count[5]), .O(o));
  (* DONT_TOUCH = "TRUE" *) FDRE #(.INIT(1'b0)) probe_ff (.C(clk), .CE(1'b1), .R(1'b0), .D(o), .Q());
endmodule
