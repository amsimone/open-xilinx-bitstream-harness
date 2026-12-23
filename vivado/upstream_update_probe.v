// Fixtures for vivado/verify_upstream_update.py, which writes the parameters of each case.
module perf_probe #(parameter FEEDBACK = 0) (input wire clk, input wire switch0, input wire switch1, output wire led);
    wire buffered, system, feedback;
    wire [3:0] outputs;
    IBUF input_buffer (.I(clk), .O(buffered));
    BUFG system_buffer (.I(buffered), .O(system));
    (* DONT_TOUCH = "TRUE" *)
    MMCME2_ADV #(.CLKIN1_PERIOD(10.0), .CLKFBOUT_MULT_F(10.0), .CLKOUT0_DIVIDE_F(10.0), .CLKOUT1_DIVIDE(20),
                 .CLKOUT2_DIVIDE(25), .CLKOUT3_DIVIDE(40)) clocks (
        .CLKIN1(system), .CLKIN2(1'b0), .CLKINSEL(1'b1), .CLKFBIN(feedback), .CLKFBOUT(feedback),
        .CLKOUT0(outputs[0]), .CLKOUT1(outputs[1]), .CLKOUT2(outputs[2]), .CLKOUT3(outputs[3]),
        .RST(1'b0), .PWRDWN(1'b0), .DADDR(7'b0), .DCLK(1'b0), .DEN(1'b0), .DI(16'b0), .DWE(1'b0),
        .PSCLK(1'b0), .PSEN(1'b0), .PSINCDEC(1'b0));
    localparam LOADS = FEEDBACK ? 1 : 4;
    wire [LOADS-1:0] state;
    genvar i;
    generate for (i = 0; i < LOADS; i = i + 1) begin : loads
        wire regional;
        (* DONT_TOUCH = "TRUE" *) BUFR #(.BUFR_DIVIDE("BYPASS")) buffer (
            .I(FEEDBACK ? feedback : outputs[i]), .CE(1'b1), .CLR(1'b0), .O(regional));
        (* DONT_TOUCH = "TRUE" *) FDRE load (.C(regional), .CE(1'b1), .R(1'b0), .D(switch0), .Q(state[i]));
    end endgenerate
    assign led = ^state ^ switch1;
endmodule

module refclk_probe #(parameter ODIV0 = 0, ODIV1 = 0) (
    input wire clk, input wire switch0, input wire switch1, output wire led,
    input wire ref0_p, input wire ref0_n, input wire ref1_p, input wire ref1_n);
    wire [1:0] direct, divided, global_clock;
    reg [1:0] state = 0;
    (* DONT_TOUCH = "TRUE" *) IBUFDS_GTE2 pad0 (.I(ref0_p), .IB(ref0_n), .CEB(1'b0), .O(direct[0]), .ODIV2(divided[0]));
    (* DONT_TOUCH = "TRUE" *) IBUFDS_GTE2 pad1 (.I(ref1_p), .IB(ref1_n), .CEB(1'b0), .O(direct[1]), .ODIV2(divided[1]));
    BUFG buffer0 (.I(ODIV0 ? divided[0] : direct[0]), .O(global_clock[0]));
    BUFG buffer1 (.I(ODIV1 ? divided[1] : direct[1]), .O(global_clock[1]));
    always @(posedge global_clock[0]) state[0] <= switch0 ^ state[0];
    always @(posedge global_clock[1]) state[1] <= switch1 ^ state[1];
    reg sample = 0;
    always @(posedge clk) sample <= switch0;
    assign led = ^state ^ sample;
endmodule

// LIVE 0 ties every control input; 1 drives the register port; 2 drives only DCLK.
module xadc_probe #(parameter LIVE = 0) (input wire clk, input wire switch0, input wire switch1, output wire led);
    wire over_temperature;
    reg sample = 0, enable = 0;
    always @(posedge clk) begin sample <= switch0 ^ over_temperature; enable <= switch1; end
    (* DONT_TOUCH = "TRUE" *) XADC monitor (
        .DCLK(LIVE != 0 ? clk : 1'b0), .DEN(LIVE == 1 ? enable : 1'b0), .DWE(1'b0), .DADDR(7'b0), .DI(16'b0),
        .RESET(1'b0), .CONVST(1'b0), .CONVSTCLK(1'b0), .VP(1'b0), .VN(1'b0), .VAUXP(16'b0), .VAUXN(16'b0),
        .OT(over_temperature));
    assign led = sample ^ (LIVE == 1 & enable);
endmodule
