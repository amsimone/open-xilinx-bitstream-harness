module oserdes_probe(input wire clk, input wire switch0, input wire switch1, output wire led);
    wire fb, clk_fast_raw, clk_div_raw, clk_fast, clk_div;
    wire oq, tq;
    MMCME2_BASE #(
        .CLKIN1_PERIOD(10.0), .CLKFBOUT_MULT_F(10.0), .DIVCLK_DIVIDE(1),
        .CLKOUT0_DIVIDE_F(10.0), .CLKOUT1_DIVIDE(20)
    ) clocks (
        .CLKIN1(clk), .CLKFBIN(fb), .CLKFBOUT(fb), .RST(1'b0), .PWRDWN(1'b0),
        .CLKOUT0(clk_fast_raw), .CLKOUT1(clk_div_raw)
    );
    BUFG fast_buffer (.I(clk_fast_raw), .O(clk_fast));
    BUFG slow_buffer (.I(clk_div_raw), .O(clk_div));

    (* DONT_TOUCH = "TRUE", LOC = "OLOGIC_X0Y43" *)
    OSERDESE2 #(
        .DATA_RATE_OQ("DDR"), .DATA_WIDTH(4), .DATA_RATE_TQ("DDR"), .TRISTATE_WIDTH(4),
        .INIT_OQ(1'b0), .INIT_TQ(1'b0), .SRVAL_OQ(1'b0), .SRVAL_TQ(1'b0)
    ) serializer (
        .CLK(clk_fast), .CLKDIV(clk_div), .RST(switch1), .OCE(1'b1), .TCE(1'b1),
        .D1(switch0), .D2(switch1), .D3(~switch0), .D4(~switch1),
        .D5(switch0), .D6(switch1), .D7(~switch0), .D8(~switch1),
        .T1(switch0), .T2(switch1), .T3(~switch0), .T4(~switch1),
        .SHIFTIN1(1'b0), .SHIFTIN2(1'b0), .TBYTEIN(1'b0), .OQ(oq), .TQ(tq)
    );
    OBUFT output_buffer (.I(oq), .T(tq), .O(led));
endmodule
