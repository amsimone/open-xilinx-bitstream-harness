module slicem_srl_cascade(input wire clk, input wire switch0, input wire switch1, output wire led);
    reg [4:0] address = 5'h13;
    always @(posedge clk) address <= {address[3:0], address[4] ^ address[2] ^ switch0};
    wire [15:0] sample, tail;
    assign led = ^sample;
    (* DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'h88E53649)) srl_0 (.CLK(clk), .CE(switch1), .D(address[0]), .A(address), .Q(sample[0]), .Q31(tail[0]));
    (* DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'h88D290F1)) srl_1 (.CLK(clk), .CE(switch1), .D(address[1]), .A(address), .Q(sample[1]), .Q31(tail[1]));
    (* DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'h888A7B39)) srl_2 (.CLK(clk), .CE(switch1), .D(address[2]), .A(address), .Q(sample[2]), .Q31(tail[2]));
    (* DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'h8843C261)) srl_3 (.CLK(clk), .CE(switch1), .D(address[3]), .A(address), .Q(sample[3]), .Q31(tail[3]));
    (* DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'h883BACA9)) srl_4 (.CLK(clk), .CE(switch1), .D(address[0]), .A(address), .Q(sample[4]), .Q31(tail[4]));
    (* DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'h89F377D1)) srl_5 (.CLK(clk), .CE(switch1), .D(tail[4]), .A(address), .Q(sample[5]), .Q31(tail[5]));
    (* DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'h89A8DE19)) srl_6 (.CLK(clk), .CE(switch1), .D(tail[5]), .A(address), .Q(sample[6]), .Q31(tail[6]));
    (* DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'h8960B941)) srl_7 (.CLK(clk), .CE(switch1), .D(tail[6]), .A(address), .Q(sample[7]), .Q31(tail[7]));
    (* DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'h89580389)) srl_8 (.CLK(clk), .CE(switch1), .D(address[0]), .A(address), .Q(sample[8]), .Q31(tail[8]));
    (* DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'h8911EA31)) srl_9 (.CLK(clk), .CE(switch1), .D(address[1]), .A(address), .Q(sample[9]), .Q31(tail[9]));
    (* DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'h8AC9B579)) srl_10 (.CLK(clk), .CE(switch1), .D(address[2]), .A(address), .Q(sample[10]), .Q31(tail[10]));
    (* DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'h8A811FA1)) srl_11 (.CLK(clk), .CE(switch1), .D(address[3]), .A(address), .Q(sample[11]), .Q31(tail[11]));
    (* DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'h8A7EE6E9)) srl_12 (.CLK(clk), .CE(switch1), .D(address[0]), .A(address), .Q(sample[12]), .Q31(tail[12]));
    (* DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'h8A364111)) srl_13 (.CLK(clk), .CE(switch1), .D(tail[12]), .A(address), .Q(sample[13]), .Q31(tail[13]));
    (* DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'h8BEE2859)) srl_14 (.CLK(clk), .CE(switch1), .D(tail[13]), .A(address), .Q(sample[14]), .Q31(tail[14]));
    (* DONT_TOUCH = "TRUE" *)
    SRLC32E #(.INIT(32'h8BA7F281)) srl_15 (.CLK(clk), .CE(switch1), .D(tail[14]), .A(address), .Q(sample[15]), .Q31(tail[15]));
endmodule
