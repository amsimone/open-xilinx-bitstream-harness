module ff_reset_pair(
    input wire clk,
    input wire switch0,
    input wire switch1,
    output wire led
);
    wire reset_q;
    wire set_q;

    FDRE #(.INIT(1'b0)) reset_ff (.C(clk), .CE(1'b1), .D(switch1), .R(switch0), .Q(reset_q));
    FDSE #(.INIT(1'b0)) set_ff (.C(clk), .CE(1'b1), .D(switch1), .S(switch0), .Q(set_q));

    assign led = reset_q ^ set_q;
endmodule
