module timing_probe (
    input clk,
    input switch0,
    input switch1,
    output led
);
    wire sample0;
    wire sample1;
    wire input0;
    wire input1;
    wire lut_result;

    // Each mechanical switch is asynchronous to the board oscillator.
    (* ASYNC_REG = "TRUE", DONT_TOUCH = "TRUE" *)
    FDRE #(.INIT(1'b0)) sample_switch0 (.C(clk), .CE(1'b1), .D(switch0), .R(1'b0), .Q(sample0));
    (* ASYNC_REG = "TRUE", DONT_TOUCH = "TRUE" *)
    FDRE #(.INIT(1'b0)) launch0 (.C(clk), .CE(1'b1), .D(sample0), .R(1'b0), .Q(input0));
    (* ASYNC_REG = "TRUE", DONT_TOUCH = "TRUE" *)
    FDRE #(.INIT(1'b0)) sample_switch1 (.C(clk), .CE(1'b1), .D(switch1), .R(1'b0), .Q(sample1));
    (* ASYNC_REG = "TRUE", DONT_TOUCH = "TRUE" *)
    FDRE #(.INIT(1'b0)) launch1 (.C(clk), .CE(1'b1), .D(sample1), .R(1'b0), .Q(input1));

    (* DONT_TOUCH = "TRUE" *)
    LUT2 #(.INIT(4'h6)) probe_lut (.I0(input0), .I1(input1), .O(lut_result));

    (* DONT_TOUCH = "TRUE" *)
    FDRE #(.INIT(1'b0)) capture (.C(clk), .CE(1'b1), .D(lut_result), .R(1'b0), .Q(led));
endmodule
