module slicem_storage_probe(input wire clk, input wire switch0, input wire switch1, output wire led);
    reg [5:0] address = 6'h21;
    always @(posedge clk) address <= {address[4:0], address[5] ^ address[4] ^ switch0};

    wire ram32_q, ram64_q, srl16_q, srl32_q;
    RAM32X1S #(.INIT(32'hA3B4C716)) ram32 (
        .A0(address[0]), .A1(address[1]), .A2(address[2]), .A3(address[3]), .A4(address[4]),
        .D(address[5]), .WCLK(clk), .WE(switch1), .O(ram32_q)
    );
    RAM64X1S #(.INIT(64'h318E0096FACC45A1)) ram64 (
        .A0(address[0]), .A1(address[1]), .A2(address[2]), .A3(address[3]), .A4(address[4]), .A5(address[5]),
        .D(address[0]), .WCLK(clk), .WE(switch1), .O(ram64_q)
    );
    SRL16E #(.INIT(16'h9CAF)) srl16 (
        .A0(address[0]), .A1(address[1]), .A2(address[2]), .A3(address[3]),
        .D(address[4]), .CLK(clk), .CE(switch1), .Q(srl16_q)
    );
    SRLC32E #(.INIT(32'h8931687B)) srl32 (
        .A(address[4:0]), .D(address[2]), .CLK(clk), .CE(switch1), .Q(srl32_q), .Q31()
    );
    assign led = ram32_q ^ ram64_q ^ srl16_q ^ srl32_q;
endmodule
