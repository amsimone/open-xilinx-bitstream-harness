module slicem_wide_ram(input wire clk, input wire switch0, input wire switch1, output wire led);
    reg [7:0] address = 8'hC3;
    always @(posedge clk) address <= {address[6:0], address[7] ^ address[5] ^ switch0};
    wire [5:0] contents;
    assign led = ^contents;
    (* DONT_TOUCH = "TRUE", LOC = "SLICE_X12Y100" *)
    RAM64X1S #(.INIT(64'h8002B54F270A7E52)) bank_0 (.A0(address[0]), .A1(address[1]), .A2(address[2]), .A3(address[3]), .A4(address[4]), .A5(address[5]), .D(address[0]), .WCLK(clk), .WE(switch1), .O(contents[0]));
    (* DONT_TOUCH = "TRUE", LOC = "SLICE_X12Y101" *)
    RAM128X1S #(.INIT(128'h696F11F7913D8217BA5FFD8759D52500)) bank_1 (.A0(address[0]), .A1(address[1]), .A2(address[2]), .A3(address[3]), .A4(address[4]), .A5(address[5]), .A6(address[6]), .D(address[0]), .WCLK(clk), .WE(switch1), .O(contents[1]));
    (* DONT_TOUCH = "TRUE", LOC = "SLICE_X12Y102" *)
    RAM256X1S #(.INIT(256'h734B0EAEBB23D2911C8A46D183893EE9CE55CAE665FAFC2C0E8BBB3964588C28)) bank_2 (.A(address), .D(address[0]), .WCLK(clk), .WE(switch1), .O(contents[2]));
    (* DONT_TOUCH = "TRUE", LOC = "SLICE_X14Y100" *)
    RAM64X1S #(.INIT(64'h34BD4C3E13D29BA2)) bank_3 (.A0(address[0]), .A1(address[1]), .A2(address[2]), .A3(address[3]), .A4(address[4]), .A5(address[5]), .D(address[0]), .WCLK(clk), .WE(address[6]), .O(contents[3]));
    (* DONT_TOUCH = "TRUE", LOC = "SLICE_X14Y101" *)
    RAM128X1S #(.INIT(128'h4682D95F97657C6FDFB60C7B2E0ACD2F)) bank_4 (.A0(address[0]), .A1(address[1]), .A2(address[2]), .A3(address[3]), .A4(address[4]), .A5(address[5]), .A6(address[6]), .D(address[0]), .WCLK(clk), .WE(switch1), .O(contents[4]));
    (* DONT_TOUCH = "TRUE", LOC = "SLICE_X14Y102" *)
    RAM256X1S #(.INIT(256'hB77EF8F68608EC772D6132F392F60E470D6ECEF5E21EB42DBD981192F9020B61)) bank_5 (.A(address), .D(address[0]), .WCLK(clk), .WE(switch1), .O(contents[5]));
endmodule
