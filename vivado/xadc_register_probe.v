module xadc_register_probe(input wire clk, input wire switch0, input wire switch1, output wire led);
    reg [1:0] divider = 0;
    always @(posedge clk) divider <= divider + 1'b1;
    wire ready;
    wire [15:0] measurement;
    (* DONT_TOUCH = "TRUE" *) XADC #(.INIT_50(16'h0000), .INIT_51(16'h0000), .INIT_52(16'h0000)) monitor (
        .DCLK(divider[1]), .DADDR(7'b0), .DI(16'b0), .DEN(switch0), .DWE(1'b0), .RESET(switch1),
        .CONVST(1'b0), .CONVSTCLK(1'b0), .VP(1'b0), .VN(1'b0), .VAUXP(16'b0), .VAUXN(16'b0),
        .DO(measurement), .DRDY(ready)
    );
    assign led = ^{measurement, ready};
endmodule
