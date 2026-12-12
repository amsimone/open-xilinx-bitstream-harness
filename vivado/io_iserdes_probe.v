module iserdes_probe(input wire clk, input wire [1:0] serial_data, input wire control,
                     output wire led);
    wire fb, clk_fast_raw, clk_div_raw, clk_fast, clk_div;
    wire [7:0] captured;
    MMCME2_BASE #(
        .CLKIN1_PERIOD(10.0), .CLKFBOUT_MULT_F(10.0), .DIVCLK_DIVIDE(1),
        .CLKOUT0_DIVIDE_F(10.0), .CLKOUT1_DIVIDE(20)
    ) clocks (
        .CLKIN1(clk), .CLKFBIN(fb), .CLKFBOUT(fb), .RST(1'b0), .PWRDWN(1'b0),
        .CLKOUT0(clk_fast_raw), .CLKOUT1(clk_div_raw)
    );
    BUFG fast_buffer (.I(clk_fast_raw), .O(clk_fast));
    BUFG slow_buffer (.I(clk_div_raw), .O(clk_div));

    genvar index;
    for (index = 0; index < 2; index = index + 1) begin : receiver
        (* DONT_TOUCH = "TRUE" *)
        ISERDESE2 #(
            .DATA_RATE("DDR"), .DATA_WIDTH(4), .INTERFACE_TYPE("NETWORKING"),
            .NUM_CE(2), .IOBDELAY("NONE"), .SERDES_MODE("MASTER")
        ) capture (
            .CLK(clk_fast), .CLKB(~clk_fast), .CLKDIV(clk_div),
            .CE1(1'b1), .CE2(1'b1), .RST(control), .BITSLIP(control),
            .D(serial_data[index]), .DDLY(1'b0), .OFB(1'b0),
            .CLKDIVP(1'b0), .OCLK(1'b0), .OCLKB(1'b0),
            .DYNCLKDIVSEL(control), .DYNCLKSEL(control), .SHIFTIN1(1'b0), .SHIFTIN2(1'b0),
            .Q1(captured[4 * index]), .Q2(captured[4 * index + 1]),
            .Q3(captured[4 * index + 2]), .Q4(captured[4 * index + 3])
        );
    end
    assign led = ^captured;
endmodule
