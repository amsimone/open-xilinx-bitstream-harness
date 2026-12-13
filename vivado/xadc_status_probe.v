module xadc_status_probe(input wire clk, input wire switch0, input wire switch1, output wire led);
    reg [1:0] divider = 0;
    always @(posedge clk) divider <= divider + 1'b1;
    wire [7:0] alarm;
    wire [4:0] channel;
    wire busy, eoc, eos, jtag_busy, jtag_locked, jtag_modified, over_temperature;
    (* DONT_TOUCH = "TRUE" *) XADC monitor (
        .DCLK(divider[1]), .DADDR(7'b0), .DI(16'b0), .DEN(switch0), .DWE(1'b0), .RESET(switch1),
        .CONVST(1'b0), .CONVSTCLK(1'b0), .VP(1'b0), .VN(1'b0), .VAUXP(16'b0), .VAUXN(16'b0),
        .ALM(alarm), .CHANNEL(channel), .BUSY(busy), .EOC(eoc), .EOS(eos), .JTAGBUSY(jtag_busy),
        .JTAGLOCKED(jtag_locked), .JTAGMODIFIED(jtag_modified), .OT(over_temperature)
    );
    assign led = ^{alarm, channel, busy, eoc, eos, jtag_busy, jtag_locked, jtag_modified, over_temperature};
endmodule
