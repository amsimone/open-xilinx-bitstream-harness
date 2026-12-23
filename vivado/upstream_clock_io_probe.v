// Fixtures for vivado/verify_upstream_clock_io.py.
module bufmr_probe(input wire clk, input wire switch0, input wire switch1, output wire led);
    wire buffered, multi, regional;
    reg source = 0;
    IBUF input_buffer (.I(clk), .O(buffered));
    always @(posedge buffered) source <= switch1;
    (* DONT_TOUCH = "TRUE" *) BUFMRCE #(.CE_TYPE("SYNC"), .INIT_OUT(0)) multi_buffer (.I(source), .CE(switch0), .O(multi));
    (* DONT_TOUCH = "TRUE" *) BUFR #(.BUFR_DIVIDE("BYPASS")) region (.I(multi), .CE(1'b1), .CLR(1'b0), .O(regional));
    (* DONT_TOUCH = "TRUE" *) FDRE load (.C(regional), .CE(1'b1), .R(1'b0), .D(switch0), .Q(led));
endmodule

module ccio_probe(input wire [1:0] pad, input wire enable, output wire [1:0] led);
    genvar i;
    generate for (i = 0; i < 2; i = i + 1) begin : path
        wire buffered, multi, regional;
        IBUF input_buffer (.I(pad[i]), .O(buffered));
        (* DONT_TOUCH = "TRUE" *) BUFMRCE #(.CE_TYPE("SYNC"), .INIT_OUT(0)) multi_buffer (.I(buffered), .CE(enable), .O(multi));
        (* DONT_TOUCH = "TRUE" *) BUFR #(.BUFR_DIVIDE("BYPASS")) region (.I(multi), .CE(1'b1), .CLR(1'b0), .O(regional));
        (* DONT_TOUCH = "TRUE" *) FDRE load (.C(regional), .CE(1'b1), .R(1'b0), .D(enable), .Q(led[i]));
    end endgenerate
endmodule

module output_probe #(parameter COUNT = 1) (output wire [COUNT-1:0] pad);
    wire clock;
    (* DONT_TOUCH = "TRUE" *) STARTUPE2 startup (.CFGMCLK(clock), .CLK(1'b0), .GSR(1'b0), .GTS(1'b0), .KEYCLEARB(1'b1),
        .PACK(1'b0), .USRCCLKO(1'b0), .USRCCLKTS(1'b1), .USRDONEO(1'b1), .USRDONETS(1'b1));
    (* DONT_TOUCH = "TRUE" *) reg [COUNT-1:0] state = 0;
    always @(posedge clock) state <= {state[COUNT-2:0], ~state[COUNT-1]};
    genvar i;
    generate for (i = 0; i < COUNT; i = i + 1) begin : pins OBUF buffer (.I(state[i]), .O(pad[i])); end endgenerate
endmodule
