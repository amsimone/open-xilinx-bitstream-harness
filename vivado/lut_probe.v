module lut_probe (
    input clk,
    input switch0,
    input switch1,
    output led
);
    wire lut_out;

    (* DONT_TOUCH = "true" *)
    LUT2 #(.INIT(4'h6)) probe_lut (
        .I0(switch0), .I1(switch1), .O(lut_out)
    );

    FDRE #(.INIT(1'b0)) probe_ff (
        .C(clk), .CE(1'b1), .D(lut_out), .R(1'b0), .Q(led)
    );
endmodule
