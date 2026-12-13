module phaser_perfclk_probe(input wire clk, input wire switch0, input wire switch1, output wire led);
    wire osc, system_clock, feedback, raw_feedback, frequency_ref, memory_ref;
    wire phaser_ref_locked, phaser_clock, regional_clock;
    IBUF oscillator (.I(clk), .O(osc));
    BUFG system_buffer (.I(osc), .O(system_clock));
    BUFG feedback_buffer (.I(raw_feedback), .O(feedback));
    (* LOC = "MMCME2_ADV_X1Y0" *) MMCME2_BASE #(
        .CLKIN1_PERIOD(10.0), .DIVCLK_DIVIDE(1), .CLKFBOUT_MULT_F(8.0),
        .CLKOUT0_DIVIDE_F(2.0), .CLKOUT1_DIVIDE(4)
    ) oscillator_multiplier (
        .CLKIN1(osc), .CLKFBIN(feedback), .CLKFBOUT(raw_feedback),
        .CLKOUT0(frequency_ref), .CLKOUT1(memory_ref), .RST(switch1), .PWRDWN(1'b0)
    );
    (* LOC = "PHASER_REF_X1Y0", DONT_TOUCH = "TRUE" *) PHASER_REF reference (
        .CLKIN(frequency_ref), .PWRDWN(1'b0), .RST(switch1), .LOCKED(phaser_ref_locked)
    );
    (* LOC = "PHASER_IN_PHY_X1Y0", DONT_TOUCH = "TRUE" *) PHASER_IN_PHY #(
        .REFCLK_PERIOD(2.5), .MEMREFCLK_PERIOD(5.0), .PHASEREFCLK_PERIOD(5.0), .OUTPUT_CLK_SRC("FREQ_REF")
    ) phaser (
        .FREQREFCLK(frequency_ref), .MEMREFCLK(memory_ref), .PHASEREFCLK(), .SYSCLK(system_clock),
        .BURSTPENDINGPHY(1'b0), .COUNTERLOADEN(1'b0), .COUNTERLOADVAL(6'b0), .COUNTERREADEN(1'b0),
        .ENCALIBPHY(2'b0), .FINEENABLE(1'b0), .FINEINC(1'b0), .RANKSELPHY(2'b0), .RST(switch1),
        .RSTDQSFIND(1'b0), .SYNCIN(1'b0), .RCLK(phaser_clock)
    );
    (* LOC = "BUFR_X1Y0", DONT_TOUCH = "TRUE" *) BUFR #(.BUFR_DIVIDE("BYPASS"), .SIM_DEVICE("7SERIES")) region (
        .I(phaser_clock), .O(regional_clock), .CE(1'b1), .CLR(1'b0)
    );
    (* LOC = "SLICE_X44Y4" *) FDRE #(.INIT(1'b0)) sample (
        .C(regional_clock), .D(switch0), .R(1'b0), .CE(1'b1), .Q(led)
    );
endmodule
