module idelay_iddr_probe(
    input wire clk,
    input wire switch0,
    input wire switch1,
    output wire led
);
    wire osc;
    wire capture_clock;
    wire reference_clock_unbuffered;
    wire reference_clock;
    wire feedback_unbuffered;
    wire feedback;
    wire clock_locked;
    wire delay_ready;
    wire input_data;
    wire delayed;
    wire rising;
    wire falling;

    IBUF oscillator (.I(clk), .O(osc));
    BUFG capture_buf (.I(osc), .O(capture_clock));
    MMCME2_BASE #(
        .CLKIN1_PERIOD(10.0), .DIVCLK_DIVIDE(1),
        .CLKFBOUT_MULT_F(10.0), .CLKOUT0_DIVIDE_F(5.0)
    ) multiplier (
        .CLKIN1(osc), .CLKFBIN(feedback), .CLKFBOUT(feedback_unbuffered),
        .CLKOUT0(reference_clock_unbuffered), .LOCKED(clock_locked),
        .RST(switch1), .PWRDWN(1'b0)
    );
    BUFG feedback_buf (.I(feedback_unbuffered), .O(feedback));
    BUFG reference_buf (.I(reference_clock_unbuffered), .O(reference_clock));
    (* IODELAY_GROUP = "probe_delay" *)
    IDELAYCTRL controller (.REFCLK(reference_clock), .RST(!clock_locked), .RDY(delay_ready));

    IBUF data_buffer (.I(switch0), .O(input_data));
    (* IODELAY_GROUP = "probe_delay", DONT_TOUCH = "true" *)
    IDELAYE2 #(
        .DELAY_SRC("IDATAIN"), .IDELAY_TYPE("FIXED"), .IDELAY_VALUE(0),
        .HIGH_PERFORMANCE_MODE("FALSE"), .REFCLK_FREQUENCY(200.0),
        .SIGNAL_PATTERN("DATA")
    ) delay (
        .IDATAIN(input_data), .DATAIN(1'b0), .DATAOUT(delayed),
        .C(1'b0), .CE(1'b0), .INC(1'b0), .LD(1'b0),
        .LDPIPEEN(1'b0), .REGRST(1'b0), .CINVCTRL(1'b0), .CNTVALUEIN(5'b0)
    );

    (* DONT_TOUCH = "true" *)
    IDDR #(.DDR_CLK_EDGE("SAME_EDGE"), .SRTYPE("SYNC")) capture (
        .C(capture_clock), .CE(1'b1), .D(delayed), .R(switch1), .S(1'b0),
        .Q1(rising), .Q2(falling)
    );
    assign led = rising ^ falling ^ delay_ready;
endmodule
