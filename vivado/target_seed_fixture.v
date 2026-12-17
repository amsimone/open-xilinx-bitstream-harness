// Board-independent seed fixture for the additional board targets.
// No top-level ports, so the bitstream drives no package pins on any board.
// The configuration clock (CFGMCLK) from the STARTUP primitive feeds a global
// buffer and an 8-bit counter kept by DONT_TOUCH.
module top #(parameter ULTRASCALE = 0) ();
  wire cfgmclk;
  wire clk;
  generate
    if (ULTRASCALE) begin : g_startup
      STARTUPE3 startup (
        .CFGMCLK(cfgmclk), .GSR(1'b0), .GTS(1'b0), .KEYCLEARB(1'b1),
        .PACK(1'b0), .USRCCLKO(1'b0), .USRCCLKTS(1'b1),
        .USRDONEO(1'b1), .USRDONETS(1'b1), .FCSBO(1'b1), .FCSBTS(1'b1),
        .DO(4'b0000), .DTS(4'b1111));
    end else begin : g_startup
      STARTUPE2 startup (
        .CFGMCLK(cfgmclk), .CLK(1'b0), .GSR(1'b0), .GTS(1'b0),
        .KEYCLEARB(1'b1), .PACK(1'b0), .USRCCLKO(1'b0), .USRCCLKTS(1'b1),
        .USRDONEO(1'b1), .USRDONETS(1'b1));
    end
  endgenerate
  BUFG bufg (.I(cfgmclk), .O(clk));
  (* DONT_TOUCH = "TRUE" *) reg [7:0] count = 8'h5a;
  always @(posedge clk) count <= count + 8'd1;
endmodule
