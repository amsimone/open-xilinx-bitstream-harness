module pll_controls(input wire clk, input wire switch0, input wire switch1, output wire led);
    wire feedback, locked;
    wire [1:0] raw, domain;
    reg [1:0] state = 0;
    (* DONT_TOUCH = "TRUE", LOC = "PLLE2_ADV_X1Y0" *) PLLE2_ADV #(
        .BANDWIDTH("OPTIMIZED"), .CLKIN1_PERIOD(10.0), .CLKIN2_PERIOD(10.0),
        .COMPENSATION("INTERNAL"), .CLKFBOUT_MULT(10), .DIVCLK_DIVIDE(1),
        .CLKOUT0_DIVIDE(10), .CLKOUT1_DIVIDE(20)
    ) clocks (
        .CLKIN1(clk), .CLKIN2(clk), .CLKINSEL(switch0), .CLKFBIN(feedback), .CLKFBOUT(feedback),
        .LOCKED(locked), .DCLK(1'b0), .DADDR(7'b0), .DI(16'b0), .DEN(1'b0), .DWE(1'b0),
        .RST(switch1), .PWRDWN(switch0), .CLKOUT0(raw[0]), .CLKOUT1(raw[1])
    );
    for (genvar index = 0; index < 2; index = index + 1) begin : outputs
        BUFG buffer (.I(raw[index]), .O(domain[index]));
        always @(posedge domain[index]) state[index] <= state[index] ^ switch0;
    end
    assign led = ^{state, locked};
endmodule
