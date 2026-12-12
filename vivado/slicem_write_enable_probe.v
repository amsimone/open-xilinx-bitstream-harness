module slicem_wemux_probe(input wire clk, input wire switch0, input wire switch1, output wire led);
    reg [5:0] a = 6'h23;
    always @(posedge clk) a <= {a[4:0],a[5] ^ a[4] ^ switch0};
    wire [7:0] outputs;
    assign led = ^outputs;
    (* LOC = "SLICE_X12Y108", DONT_TOUCH = "TRUE" *)
    RAM64X1S #(.INIT(64'h9632ADF05741BC6E)) ram_0 (.A0(a[0]), .A1(a[1]), .A2(a[2]), .A3(a[3]), .A4(a[4]), .A5(a[5]), .D(a[0]), .WCLK(clk), .WE(switch1), .O(outputs[0]));
    (* LOC = "SLICE_X12Y108", BEL = "AFF", DONT_TOUCH = "TRUE" *)
    FDRE ff_0 (.C(clk), .R(1'b0), .CE(switch1), .D(a[1]), .Q(outputs[1]));
    (* LOC = "SLICE_X12Y109", DONT_TOUCH = "TRUE" *)
    RAM64X1S #(.INIT(64'h9632ADF05741BC6E)) ram_1 (.A0(a[0]), .A1(a[1]), .A2(a[2]), .A3(a[3]), .A4(a[4]), .A5(a[5]), .D(a[0]), .WCLK(clk), .WE(switch1), .O(outputs[2]));
    (* LOC = "SLICE_X12Y109", BEL = "AFF", DONT_TOUCH = "TRUE" *)
    FDRE ff_1 (.C(clk), .R(1'b0), .CE(switch0), .D(a[1]), .Q(outputs[3]));
    (* LOC = "SLICE_X14Y108", DONT_TOUCH = "TRUE" *)
    RAM64X1S #(.INIT(64'h9632ADF05741BC6E)) ram_2 (.A0(a[0]), .A1(a[1]), .A2(a[2]), .A3(a[3]), .A4(a[4]), .A5(a[5]), .D(a[0]), .WCLK(clk), .WE(switch1), .O(outputs[4]));
    (* LOC = "SLICE_X14Y108", BEL = "AFF", DONT_TOUCH = "TRUE" *)
    FDRE ff_2 (.C(clk), .R(1'b0), .CE(switch1), .D(a[1]), .Q(outputs[5]));
    (* LOC = "SLICE_X14Y109", DONT_TOUCH = "TRUE" *)
    RAM64X1S #(.INIT(64'h9632ADF05741BC6E)) ram_3 (.A0(a[0]), .A1(a[1]), .A2(a[2]), .A3(a[3]), .A4(a[4]), .A5(a[5]), .D(a[0]), .WCLK(clk), .WE(switch1), .O(outputs[6]));
    (* LOC = "SLICE_X14Y109", BEL = "AFF", DONT_TOUCH = "TRUE" *)
    FDRE ff_3 (.C(clk), .R(1'b0), .CE(switch0), .D(a[1]), .Q(outputs[7]));
endmodule
