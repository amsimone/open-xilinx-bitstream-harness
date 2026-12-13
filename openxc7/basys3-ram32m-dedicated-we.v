module ram32m_probe(input wire clk, input wire switch0, input wire switch1, output wire led);
    reg [4:0] address = 5'b11001;
    always @(posedge clk) address <= {address[3:0], address[4] ^ address[2] ^ switch0};
    wire [7:0] sampled;
    (* BEL = "SLICE_X2Y15/A6LUT" *) RAM32M #(.INIT_A(64'h73e15b2496a830df), .INIT_B(64'hacf09523851674eb),
             .INIT_C(64'h25c8f9631ab407de), .INIT_D(64'h3f08b76421edc59a)) memory (
        .ADDRA(address), .ADDRB(address), .ADDRC(address), .ADDRD(address),
        .DIA(address[1:0]), .DIB(address[2:1]), .DIC(address[3:2]), .DID(address[4:3]),
        .WCLK(clk), .WE(switch1), .DOA(sampled[1:0]), .DOB(sampled[3:2]),
        .DOC(sampled[5:4]), .DOD(sampled[7:6])
    );
    wire occupied;
    (* BEL = "SLICE_X2Y15/AFF", keep = "true" *)
    FDRE guard (.C(clk), .CE(switch0), .R(1'b0), .D(address[1]), .Q(occupied));
    assign led = ^{sampled, occupied};
endmodule
