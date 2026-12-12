module slicem_mc31_output(input wire clk, input wire switch0, input wire switch1, output wire led);
    reg [4:0] address = 5'h0b;
    always @(posedge clk) address <= {address[3:0], address[4] ^ address[1] ^ switch0};
    wire [3:0] result;
    assign led = ^result;
    (* LOC = "SLICE_X12Y122", DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'hD7B49650)) srl_0 (.D(address[0]), .A(address), .CE(switch1), .CLK(clk), .Q(), .Q31(result[0]));
    (* LOC = "SLICE_X14Y122", DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'hD7B49650)) srl_1 (.D(address[0]), .A(address), .CE(switch1), .CLK(clk), .Q(), .Q31(result[1]));
    (* LOC = "SLICE_X12Y120", DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'hD7B49650)) srl_2 (.D(address[0]), .A(address), .CE(switch1), .CLK(clk), .Q(result[2]), .Q31());
    (* LOC = "SLICE_X14Y120", DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'hD7B49650)) srl_3 (.D(address[0]), .A(address), .CE(switch1), .CLK(clk), .Q(result[3]), .Q31());
endmodule
