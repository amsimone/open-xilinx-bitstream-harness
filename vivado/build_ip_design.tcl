# Build a block design from Vivado's own IP with mostly default settings, as an independent test: nothing in it comes from
# the generators of this repository. <design> is one of the names below; the part comes from XC7_PART. Ports get any free pin.
# The bitstream lands in the current directory with the same files that random_probe.tcl writes, and is not meant for a board.
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
set part $env(XC7_PART)
set design [lindex $argv 0]
create_project -force ip project -part $part
create_bd_design top
proc ip {name kind args} {
    set found [lindex [lsort -dictionary [get_ipdefs "xilinx.com:ip:$kind:*"]] end]
    set cell [create_bd_cell -type ip -vlnv $found $name]
    if {[llength $args]} {set_property -dict $args $cell}
    return $cell
}
proc wire {args} {connect_bd_net {*}[lmap pin $args {expr {[llength [get_bd_pins -quiet $pin]] ? [get_bd_pins $pin] : [get_bd_ports $pin]}}]}
proc automate {master slaves} {foreach slave $slaves {apply_bd_automation -rule xilinx.com:bd_rule:axi4 -config [list Master $master Clk Auto] [get_bd_intf_pins $slave]}}
proc external {args} {foreach pin $args {if {[llength [get_bd_intf_pins -quiet $pin]]} {make_bd_intf_pins_external [get_bd_intf_pins $pin]} else {make_bd_pins_external [get_bd_pins $pin]}}}
switch $design {
    processor {
        ip ps processing_system7 CONFIG.PCW_USE_S_AXI_HP0 1 CONFIG.PCW_USE_FABRIC_INTERRUPT 1 CONFIG.PCW_IRQ_F2P_INTR 1 CONFIG.PCW_EN_CLK1_PORT 1
        apply_bd_automation -rule xilinx.com:bd_rule:processing_system7 -config {make_external "FIXED_IO, DDR"} [get_bd_cells ps]
        ip gpio axi_gpio CONFIG.C_GPIO_WIDTH 8
        ip timer axi_timer
        ip uart axi_uartlite
        ip spi axi_quad_spi
        ip iic axi_iic
        ip dma axi_dma CONFIG.c_include_sg 0
        ip fifo axis_data_fifo
        ip xadc xadc_wiz
        ip memory axi_bram_ctrl
        automate /ps/M_AXI_GP0 {gpio/S_AXI timer/S_AXI uart/S_AXI spi/AXI_LITE iic/S_AXI dma/S_AXI_LITE xadc/s_axi_lite memory/S_AXI}
        apply_bd_automation -rule xilinx.com:bd_rule:axi4 -config {Master /dma/M_AXI_MM2S Slave /ps/S_AXI_HP0 Clk Auto} [get_bd_intf_pins ps/S_AXI_HP0]
        apply_bd_automation -rule xilinx.com:bd_rule:axi4 -config {Master /dma/M_AXI_S2MM Slave /ps/S_AXI_HP0 Clk Auto} [get_bd_intf_pins dma/M_AXI_S2MM]
        apply_bd_automation -rule xilinx.com:bd_rule:bram_cntlr -config {BRAM Auto} [get_bd_intf_pins memory/BRAM_PORTA]
        apply_bd_automation -rule xilinx.com:bd_rule:bram_cntlr -config {BRAM Auto} [get_bd_intf_pins memory/BRAM_PORTB]
        connect_bd_intf_net [get_bd_intf_pins dma/M_AXIS_MM2S] [get_bd_intf_pins fifo/S_AXIS]
        connect_bd_intf_net [get_bd_intf_pins fifo/M_AXIS] [get_bd_intf_pins dma/S_AXIS_S2MM]
        wire ps/FCLK_CLK0 fifo/s_axis_aclk
        wire [get_bd_pins dma/axi_resetn] fifo/s_axis_aresetn
        wire ps/FCLK_CLK0 spi/ext_spi_clk
        external gpio/GPIO uart/UART spi/SPI_0 iic/IIC
    }
    clocks {
        ip wizard clk_wiz CONFIG.CLKOUT2_USED true CONFIG.CLKOUT3_USED true CONFIG.CLKOUT2_REQUESTED_OUT_FREQ 75 CONFIG.CLKOUT3_REQUESTED_OUT_FREQ 33.333 CONFIG.CLKOUT2_REQUESTED_PHASE 90
        ip second clk_wiz CONFIG.PRIMITIVE PLL CONFIG.PRIM_SOURCE No_buffer CONFIG.USE_LOCKED true
        ip counter c_counter_binary CONFIG.Output_Width 32
        ip product mult_gen
        ip divide div_gen
        ip wave dds_compiler
        ip fir fir_compiler
        ip queue fifo_generator CONFIG.INTERFACE_TYPE Native CONFIG.Fifo_Implementation Independent_Clocks_Builtin_FIFO
        external wizard/clk_in1 wizard/reset
        wire wizard/clk_out1 second/clk_in1
        wire wizard/reset second/reset
        wire wizard/clk_out2 counter/CLK
        wire wizard/clk_out3 product/CLK
        wire second/clk_out1 wave/aclk
        wire second/clk_out1 fir/aclk
        wire wizard/clk_out2 divide/aclk
        wire wizard/clk_out2 queue/wr_clk
        wire wizard/clk_out3 queue/rd_clk
        wire wizard/reset queue/rst
        foreach {source sinks} {counter/Q {product/A product/B queue/din fir/s_axis_data_tdata divide/s_axis_dividend_tdata divide/s_axis_divisor_tdata}} {
            foreach sink $sinks {wire $source $sink}
        }
        ip one xlconstant
        foreach sink {fir/s_axis_data_tvalid divide/s_axis_dividend_tvalid divide/s_axis_divisor_tvalid queue/wr_en queue/rd_en} {wire one/dout $sink}
        foreach source {product/P queue/dout wave/m_axis_data_tdata fir/m_axis_data_tdata divide/m_axis_dout_tdata} {
            set name parity_[lindex [split $source /] 0]
            ip $name util_reduced_logic CONFIG.C_OPERATION xor CONFIG.C_SIZE [expr {[get_property LEFT [get_bd_pins $source]] + 1}]
            wire $source $name/Op1
            external $name/Res
        }
        external second/locked
    }
}
regenerate_bd_layout
assign_bd_address
validate_bd_design
save_bd_design
set_property synth_checkpoint_mode None [get_files top.bd]
generate_target all [get_files top.bd]
add_files [make_wrapper -files [get_files top.bd] -top]
set_property top top_wrapper [current_fileset]
update_compile_order -fileset sources_1
synth_design -top top_wrapper -part $part
set_property IOSTANDARD LVCMOS33 [get_ports -filter {NAME !~ DDR* && NAME !~ FIXED_IO* && NAME !~ Vp_Vn*}]
set_property SEVERITY {Warning} [get_drc_checks {UCIO-1 NSTD-1}]
if {[string match xc7a* $part]} {
    set_property CFGBVS VCCO [current_design]
    set_property CONFIG_VOLTAGE 3.3 [current_design]
}
set_property BITSTREAM.GENERAL.COMPRESS FALSE [current_design]
set_property BITSTREAM.GENERAL.CRC DISABLE [current_design]
opt_design; place_design; route_design
report_route_status -file reference-route.rpt
set out [open reference-pips.tsv w]
foreach net [lsort [get_nets -hierarchical -top_net_of_hierarchical_group]] {
    foreach pip [lsort [get_pips -quiet -of_objects $net]] {puts $out "$net\t$pip"}
}
close $out
set out [open reference-cells.tsv w]
foreach cell [lsort [get_cells -hierarchical -filter {IS_PRIMITIVE && LOC != ""}]] {
    puts $out "$cell\t[get_property REF_NAME $cell]\t[get_property LOC $cell]\t[get_property BEL $cell]"
}
close $out
write_checkpoint -force reference.dcp
write_bitstream -force reference.bit
