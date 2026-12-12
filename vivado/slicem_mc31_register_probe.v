module slicem_mc31_output(input wire clk, input wire switch0, input wire switch1, output wire led);
    reg [4:0] address = 5'h0b;
    always @(posedge clk) address <= {address[3:0], address[4] ^ address[1] ^ switch0};
    wire [3:0] result;
    assign led = ^result;
    wire signal_0;
    (* LOC = "SLICE_X12Y121", DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'hD7B49650)) srl_0 (.D(address[0]), .A(address), .CE(switch1), .CLK(clk), .Q(), .Q31(signal_0));
    (* LOC = "SLICE_X12Y121", BEL = "DFF", DONT_TOUCH = "TRUE" *)
    FDRE capture_0 (.C(clk), .CE(switch1), .R(1'b0), .D(signal_0), .Q(result[0]));
    wire signal_1;
    (* LOC = "SLICE_X14Y121", DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'hD7B49650)) srl_1 (.D(address[0]), .A(address), .CE(switch1), .CLK(clk), .Q(), .Q31(signal_1));
    (* LOC = "SLICE_X14Y121", BEL = "DFF", DONT_TOUCH = "TRUE" *)
    FDRE capture_1 (.C(clk), .CE(switch1), .R(1'b0), .D(signal_1), .Q(result[1]));
    wire signal_2;
    (* LOC = "SLICE_X12Y120", DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'hD7B49650)) srl_2 (.D(address[0]), .A(address), .CE(switch1), .CLK(clk), .Q(signal_2), .Q31());
    (* LOC = "SLICE_X12Y120", BEL = "DFF", DONT_TOUCH = "TRUE" *)
    FDRE capture_2 (.C(clk), .CE(switch1), .R(1'b0), .D(signal_2), .Q(result[2]));
    wire signal_3;
    (* LOC = "SLICE_X14Y120", DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'hD7B49650)) srl_3 (.D(address[0]), .A(address), .CE(switch1), .CLK(clk), .Q(signal_3), .Q31());
    (* LOC = "SLICE_X14Y120", BEL = "DFF", DONT_TOUCH = "TRUE" *)
    FDRE capture_3 (.C(clk), .CE(switch1), .R(1'b0), .D(signal_3), .Q(result[3]));
endmodule
