module slicem_mc31_output(input wire clk, input wire switch0, input wire switch1, output wire led);
    reg [4:0] address = 5'h0b;
    always @(posedge clk) address <= {address[3:0], address[4] ^ address[1] ^ switch0};
    wire [7:0] result; wire [3:0] capture;
    assign led = ^result ^ ^capture;
    (* LOC = "SLICE_X12Y125", BEL = "A6LUT", DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'hD7B49650)) srl_0 (.CLK(clk), .CE(switch1), .D(address[0]), .A(address), .Q(result[0]), .Q31());
    (* LOC = "SLICE_X12Y126", BEL = "A6LUT", DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'hD7B49650)) srl_1 (.CLK(clk), .CE(switch1), .D(address[0]), .A(address), .Q(), .Q31(result[1]));
    (* LOC = "SLICE_X12Y127", BEL = "A6LUT", DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'hD7B49650)) srl_2 (.CLK(clk), .CE(switch1), .D(address[0]), .A(address), .Q(result[2]), .Q31());
    (* LOC = "SLICE_X12Y127", BEL = "A5FF", DONT_TOUCH = "TRUE" *)
    FDRE capture_2 (.C(clk), .CE(switch1), .R(1'b0), .D(switch0), .Q(capture[0]));
    (* LOC = "SLICE_X12Y128", BEL = "A6LUT", DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'hD7B49650)) srl_3 (.CLK(clk), .CE(switch1), .D(address[0]), .A(address), .Q(), .Q31(result[3]));
    (* LOC = "SLICE_X12Y128", BEL = "A5FF", DONT_TOUCH = "TRUE" *)
    FDRE capture_3 (.C(clk), .CE(switch1), .R(1'b0), .D(switch0), .Q(capture[1]));
    (* LOC = "SLICE_X14Y125", BEL = "A6LUT", DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'hD7B49650)) srl_4 (.CLK(clk), .CE(switch1), .D(address[0]), .A(address), .Q(result[4]), .Q31());
    (* LOC = "SLICE_X14Y126", BEL = "A6LUT", DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'hD7B49650)) srl_5 (.CLK(clk), .CE(switch1), .D(address[0]), .A(address), .Q(), .Q31(result[5]));
    (* LOC = "SLICE_X14Y127", BEL = "A6LUT", DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'hD7B49650)) srl_6 (.CLK(clk), .CE(switch1), .D(address[0]), .A(address), .Q(result[6]), .Q31());
    (* LOC = "SLICE_X14Y127", BEL = "A5FF", DONT_TOUCH = "TRUE" *)
    FDRE capture_6 (.C(clk), .CE(switch1), .R(1'b0), .D(switch0), .Q(capture[2]));
    (* LOC = "SLICE_X14Y128", BEL = "A6LUT", DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'hD7B49650)) srl_7 (.CLK(clk), .CE(switch1), .D(address[0]), .A(address), .Q(), .Q31(result[7]));
    (* LOC = "SLICE_X14Y128", BEL = "A5FF", DONT_TOUCH = "TRUE" *)
    FDRE capture_7 (.C(clk), .CE(switch1), .R(1'b0), .D(switch0), .Q(capture[3]));
endmodule
