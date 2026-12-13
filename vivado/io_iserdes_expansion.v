module iserdes_expansion_probe(input wire clk, input wire serial_p, serial_n,
                               input wire control, output wire led);
    wire feedback, fast_raw, divided_raw, fast, divided;
    wire data, shift1, shift2;
    wire [9:0] sample;

    IBUFDS #(.IOSTANDARD("LVDS_25"), .DIFF_TERM("FALSE")) serial_buffer (
        .I(serial_p), .IB(serial_n), .O(data)
    );
    MMCME2_BASE #(
        .CLKIN1_PERIOD(10.0), .CLKFBOUT_MULT_F(10.0), .DIVCLK_DIVIDE(1),
        .CLKOUT0_DIVIDE_F(10.0), .CLKOUT1_DIVIDE(50)
    ) clocks (
        .CLKIN1(clk), .CLKFBIN(feedback), .CLKFBOUT(feedback), .RST(1'b0), .PWRDWN(1'b0),
        .CLKOUT0(fast_raw), .CLKOUT1(divided_raw)
    );
    BUFG fast_buffer (.I(fast_raw), .O(fast));
    BUFG divided_buffer (.I(divided_raw), .O(divided));

    (* DONT_TOUCH = "TRUE" *) ISERDESE2 #(
        .DATA_RATE("DDR"), .DATA_WIDTH(10), .INTERFACE_TYPE("NETWORKING"),
        .NUM_CE(2), .IOBDELAY("NONE"), .SERDES_MODE("MASTER")
    ) master (
        .CLK(fast), .CLKB(~fast), .CLKDIV(divided), .CLKDIVP(1'b0),
        .CE1(1'b1), .CE2(1'b1), .RST(control), .BITSLIP(1'b0),
        .D(data), .DDLY(1'b0), .OFB(1'b0), .OCLK(1'b0), .OCLKB(1'b0),
        .DYNCLKDIVSEL(1'b0), .DYNCLKSEL(1'b0), .SHIFTIN1(1'b0), .SHIFTIN2(1'b0),
        .SHIFTOUT1(shift1), .SHIFTOUT2(shift2),
        .Q1(sample[0]), .Q2(sample[1]), .Q3(sample[2]), .Q4(sample[3]),
        .Q5(sample[4]), .Q6(sample[5]), .Q7(sample[6]), .Q8(sample[7])
    );
    (* DONT_TOUCH = "TRUE" *) ISERDESE2 #(
        .DATA_RATE("DDR"), .DATA_WIDTH(10), .INTERFACE_TYPE("NETWORKING"),
        .NUM_CE(2), .IOBDELAY("NONE"), .SERDES_MODE("SLAVE")
    ) slave (
        .CLK(fast), .CLKB(~fast), .CLKDIV(divided), .CLKDIVP(1'b0),
        .CE1(1'b1), .CE2(1'b1), .RST(control), .BITSLIP(1'b0),
        .D(1'b0), .DDLY(1'b0), .OFB(1'b0), .OCLK(1'b0), .OCLKB(1'b0),
        .DYNCLKDIVSEL(1'b0), .DYNCLKSEL(1'b0), .SHIFTIN1(shift1), .SHIFTIN2(shift2),
        .Q3(sample[8]), .Q4(sample[9])
    );
    assign led = ^sample;
endmodule
