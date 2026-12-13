module dsp_pipeline_lane #(
    parameter integer A_STAGES = 0, A_CASCADE = 0,
    parameter integer B_STAGES = 0, B_CASCADE = 0,
    parameter integer M_STAGES = 0, P_STAGES = 0
)(input wire clk, input wire left, input wire right, output wire result);
    wire [47:0] product;

    (* DONT_TOUCH = "TRUE" *)
    DSP48E1 #(
        .AREG(A_STAGES), .ACASCREG(A_CASCADE), .BREG(B_STAGES), .BCASCREG(B_CASCADE),
        .MREG(M_STAGES), .PREG(P_STAGES), .USE_DPORT("FALSE"),
        .ADREG(0), .ALUMODEREG(0), .CARRYINREG(0), .CARRYINSELREG(0), .CREG(0),
        .DREG(0), .INMODEREG(0), .OPMODEREG(0),
        .USE_PATTERN_DETECT("PATDET"), .MASK(48'b0), .PATTERN(48'b0)
    ) kernel (
        .CLK(clk), .A({29'b0, left}), .B({17'b0, right}), .C(48'b0), .D(25'b0),
        .ACIN(30'b0), .BCIN(18'b0), .PCIN(48'b0), .OPMODE(7'b0000101), .ALUMODE(4'b0),
        .INMODE(5'b0), .CARRYCASCIN(1'b0), .CARRYIN(1'b0), .CARRYINSEL(3'b0), .MULTSIGNIN(1'b0),
        .CEA1(1'b1), .CEA2(1'b1), .CEB1(1'b1), .CEB2(1'b1), .CEC(1'b1), .CED(1'b1),
        .CEAD(1'b1), .CEALUMODE(1'b1), .CECTRL(1'b1), .CEINMODE(1'b1), .CECARRYIN(1'b1),
        .CEM(1'b1), .CEP(1'b1), .RSTA(1'b0), .RSTB(1'b0), .RSTC(1'b0), .RSTD(1'b0),
        .RSTALUMODE(1'b0), .RSTCTRL(1'b0), .RSTINMODE(1'b0), .RSTALLCARRYIN(1'b0),
        .RSTM(1'b0), .RSTP(1'b0), .P(product)
    );

    assign result = product[0];
endmodule

module dsp_registered_timing_probe(input wire clk, input wire switch0, input wire switch1, output wire led);
    (* KEEP = "TRUE" *) wire launch_a, launch_b, capture;
    wire product_lsb;
    (* KEEP = "TRUE", DONT_TOUCH = "TRUE" *) FDRE #(.INIT(1'b0)) launch_a_reg (
        .C(clk), .CE(1'b1), .R(1'b0), .D(switch0), .Q(launch_a)
    );
    (* KEEP = "TRUE", DONT_TOUCH = "TRUE" *) FDRE #(.INIT(1'b0)) launch_b_reg (
        .C(clk), .CE(1'b1), .R(1'b0), .D(switch1), .Q(launch_b)
    );
    (* KEEP = "TRUE", DONT_TOUCH = "TRUE" *) FDRE #(.INIT(1'b0)) capture_reg (
        .C(clk), .CE(1'b1), .R(1'b0), .D(product_lsb), .Q(capture)
    );
    (* DONT_TOUCH = "TRUE" *) dsp_pipeline_lane #(1, 1, 2, 2, 1, 1) lane (clk, launch_a, launch_b, product_lsb);
    assign led = capture;
endmodule
