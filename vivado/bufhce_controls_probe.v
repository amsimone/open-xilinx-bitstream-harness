module bufhce_controls(input wire clk, switch0, switch1, output wire led);
    wire global_clk, regional_clk;
    wire data;
    BUFG global_buffer(.I(clk), .O(global_clk));
    (* DONT_TOUCH = "TRUE", LOC = "BUFHCE_X1Y12", BEL = "BUFHCE_X1Y12/BUFHCE" *)
    BUFHCE regional_buffer(.I(global_clk), .CE(switch0), .O(regional_clk));
    (* DONT_TOUCH = "TRUE", LOC = "SLICE_X44Y55", BEL = "SLICE_X44Y55/AFF" *)
    FDRE #(.INIT(1'b0)) state(.Q(data), .C(regional_clk), .CE(1'b1), .D(switch1), .R(1'b0));
    assign led = data;
endmodule
