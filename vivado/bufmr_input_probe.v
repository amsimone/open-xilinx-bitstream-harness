// Fixture for vivado/verify_bufmr_inputs.py. FABRIC selects, per BUFMR, a register or the clock pad as its input.
module bufmr_input_probe #(parameter [1:0] FABRIC = 2'b00) (input wire [1:0] pad, input wire enable, input wire data, output wire [1:0] led);
    wire logic_clock;
    (* DONT_TOUCH = "TRUE" *) STARTUPE2 startup (.CFGMCLK(logic_clock), .CLK(1'b0), .GSR(1'b0), .GTS(1'b0), .KEYCLEARB(1'b1),
        .PACK(1'b0), .USRCCLKO(1'b0), .USRCCLKTS(1'b1), .USRDONEO(1'b1), .USRDONETS(1'b1));
    genvar i;
    generate for (i = 0; i < 2; i = i + 1) begin : path
        wire buffered, multi, regional;
        reg toggle = 0;
        IBUF input_buffer (.I(pad[i]), .O(buffered));
        always @(posedge logic_clock) toggle <= toggle ^ data ^ (FABRIC[i] & buffered);
        (* DONT_TOUCH = "TRUE" *) BUFMRCE #(.CE_TYPE("SYNC"), .INIT_OUT(0)) multi_buffer (
            .I(FABRIC[i] ? toggle : buffered), .CE(enable), .O(multi));
        (* DONT_TOUCH = "TRUE" *) BUFR #(.BUFR_DIVIDE("BYPASS")) region (.I(multi), .CE(1'b1), .CLR(1'b0), .O(regional));
        (* DONT_TOUCH = "TRUE" *) FDRE load (.C(regional), .CE(1'b1), .R(1'b0), .D(toggle), .Q(led[i]));
    end endgenerate
endmodule
