module ram36_output_probe(input wire clk, input wire switch0, input wire switch1, output wire led);
    reg [9:0] address = 0;
    always @(posedge clk) address <= address + 1'b1;

    wire [31:0] a, b;
    wire [3:0] ap, bp;
    (* DONT_TOUCH = "TRUE" *)
    RAMB36E1 #(
        .RAM_MODE("TDP"), .READ_WIDTH_A(36), .WRITE_WIDTH_A(36),
        .READ_WIDTH_B(36), .WRITE_WIDTH_B(36), .DOA_REG(1), .DOB_REG(1),
        .INIT_A(36'h9642A15C3), .INIT_B(36'h5E083ED04),
        .SRVAL_A(36'h9A318E007), .SRVAL_B(36'h73C5B100E),
        .WRITE_MODE_A("READ_FIRST"), .WRITE_MODE_B("NO_CHANGE"),
        .RSTREG_PRIORITY_A("REGCE"), .RSTREG_PRIORITY_B("RSTREG")
    ) ram (
        .CLKARDCLK(clk), .CLKBWRCLK(clk), .ENARDEN(1'b1), .ENBWREN(1'b1),
        .ADDRARDADDR({1'b1, address, 5'b0}), .ADDRBWRADDR({1'b1, ~address[9], address[8:0], 5'b0}),
        .DIADI({31'b0, switch0}), .DIBDI({31'b0, switch1}), .DIPADIP(4'b0), .DIPBDIP(4'b0),
        .WEA({4{switch0}}), .WEBWE({4'b0, {4{switch1}}}),
        .RSTRAMARSTRAM(switch0), .RSTRAMB(switch1), .RSTREGARSTREG(switch1), .RSTREGB(switch0),
        .REGCEAREGCE(switch0), .REGCEB(switch1), .CASCADEINA(1'b0), .CASCADEINB(1'b0),
        .INJECTDBITERR(1'b0), .INJECTSBITERR(1'b0),
        .DOADO(a), .DOBDO(b), .DOPADOP(ap), .DOPBDOP(bp)
    );

    assign led = ^{a, b, ap, bp};
endmodule
