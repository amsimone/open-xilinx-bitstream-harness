module idelay_variable_probe(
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
        .RST(1'b0), .PWRDWN(1'b0)
    );
    BUFG feedback_buf (.I(feedback_unbuffered), .O(feedback));
    BUFG reference_buf (.I(reference_clock_unbuffered), .O(reference_clock));
    (* IODELAY_GROUP = "probe_delay" *)
    IDELAYCTRL controller (.REFCLK(reference_clock), .RST(!clock_locked), .RDY(delay_ready));

    wire [1:0] direct, delayed_data;
    wire [4:0] observed_taps [1:0];
    reg [4:0] taps = 0;
    always @(posedge capture_clock) taps <= taps + 1'b1;

    IBUF data_buffer0 (.I(switch0), .O(direct[0]));
    IBUF data_buffer1 (.I(switch1), .O(direct[1]));
    genvar index;
    for (index = 0; index < 2; index = index + 1) begin : delays
        (* IODELAY_GROUP = "probe_delay", DONT_TOUCH = "TRUE" *)
        IDELAYE2 #(
            .DELAY_SRC("IDATAIN"), .IDELAY_TYPE("VAR_LOAD_PIPE"), .PIPE_SEL("TRUE"),
            .CINVCTRL_SEL("TRUE"), .HIGH_PERFORMANCE_MODE("FALSE"),
            .REFCLK_FREQUENCY(200.0), .SIGNAL_PATTERN("DATA")
        ) delay (
            .IDATAIN(direct[index]), .DATAIN(1'b0), .DATAOUT(delayed_data[index]),
            .C(capture_clock), .CE(taps[0]), .INC(taps[1]), .LD(taps[2]),
            .LDPIPEEN(taps[3]), .REGRST(taps[4]), .CINVCTRL(taps[index]),
            .CNTVALUEIN(taps), .CNTVALUEOUT(observed_taps[index])
        );
    end
    assign led = ^{observed_taps[0], observed_taps[1], delayed_data, delay_ready};
endmodule
