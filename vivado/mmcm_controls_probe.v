module mmcm_controls(input wire clk, input wire switch0, input wire switch1, output wire led);
    wire feedback, locked;
    wire [6:0] raw, domain;
    reg [6:0] toggled = 0;

    (* DONT_TOUCH = "TRUE", LOC = "MMCME2_ADV_X1Y0" *)
    MMCME2_ADV #(
        .CLKIN1_PERIOD(10.0), .COMPENSATION("INTERNAL"),
        .CLKFBOUT_MULT_F(10.0), .DIVCLK_DIVIDE(1),
        .CLKOUT0_DIVIDE_F(10.0), .CLKOUT1_DIVIDE(20), .CLKOUT2_DIVIDE(25),
        .CLKOUT3_DIVIDE(40), .CLKOUT4_DIVIDE(50), .CLKOUT5_DIVIDE(80), .CLKOUT6_DIVIDE(100)
    ) clocks (
        .CLKIN1(clk), .CLKIN2(1'b0), .CLKINSEL(1'b1),
        .CLKFBIN(feedback), .CLKFBOUT(feedback), .LOCKED(locked),
        .RST(switch1), .PWRDWN(1'b0), .DCLK(1'b0), .DADDR(7'b0),
        .DI(16'b0), .DEN(1'b0), .DWE(1'b0), .PSCLK(1'b0), .PSEN(1'b0), .PSINCDEC(1'b0),
        .CLKOUT0(raw[0]), .CLKOUT1(raw[1]), .CLKOUT2(raw[2]), .CLKOUT3(raw[3]),
        .CLKOUT4(raw[4]), .CLKOUT5(raw[5]), .CLKOUT6(raw[6])
    );
    for (genvar index = 0; index < 7; index = index + 1) begin : outputs
        BUFG buffer (.I(raw[index]), .O(domain[index]));
        always @(posedge domain[index]) toggled[index] <= toggled[index] ^ switch0;
    end
    assign led = ^{toggled, locked};
endmodule
