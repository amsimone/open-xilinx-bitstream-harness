# Exercise BUFHCLK0 as a PLL input in either right-hand clock region with a PLL.
if {$argc ni {1 2}} {
    error "Expected a Vivado replay DCP and an optional right-hand clock region index"
}
lassign $argv checkpoint target_region
if {$target_region eq {}} {set target_region 0}
if {$target_region ni {0 1}} {error "Expected clock region index 0 or 1"}
open_checkpoint $checkpoint
set spine [open clock-spine.tsv w]
puts $spine "tile\tclock_region\ttop_node\tbottom_node\ttop_wire_count\tbottom_wire_count"
foreach tile [lsort -dictionary [get_tiles -filter {TYPE == CLK_BUFG_REBUF}]] {
    set region [get_clock_regions -quiet -of_objects $tile]
    set top [get_nodes -quiet -of_objects [get_wires -quiet "$tile/CLK_BUFG_REBUF_R_CK_GCLK0_TOP"]]
    set bottom [get_nodes -quiet -of_objects [get_wires -quiet "$tile/CLK_BUFG_REBUF_R_CK_GCLK0_BOT"]]
    puts $spine "$tile\t$region\t$top\t$bottom\t[llength [get_wires -of_objects $top]]\t[llength [get_wires -of_objects $bottom]]"
}
close $spine
set primary [get_cells -hierarchical -filter {REF_NAME == BUFGCTRL}]
set clock [get_nets -of_objects [get_pins "$primary/O"]]
set gnd [get_nets {<const0>}]
set vcc [get_nets {<const1>}]

create_cell -reference BUFHCE regional_clock
create_cell -reference PLLE2_ADV regional_pll
set pll [get_cells regional_pll]
set_property -dict {CLKIN1_PERIOD 10.0 CLKFBOUT_MULT 10 COMPENSATION INTERNAL} $pll
create_net pll_input
create_net pll_feedback
connect_net -net $clock -objects [get_pins regional_clock/I]
connect_net -net $vcc -objects [get_pins {regional_clock/CE regional_pll/CLKINSEL}]
connect_net -net $gnd -objects [get_pins {regional_pll/PWRDWN regional_pll/RST}]
connect_net -net pll_input -objects [get_pins {regional_clock/O regional_pll/CLKIN1}]
connect_net -net pll_feedback -objects [get_pins {regional_pll/CLKFBOUT regional_pll/CLKFBIN}]
set bufh_site "BUFHCE_X1Y[expr {$target_region * 12}]/BUFHCE"
set pll_site "PLLE2_ADV_X1Y$target_region/PLLE2_ADV"
place_cell [list regional_clock $bufh_site regional_pll $pll_site]

reset_property IS_ROUTE_FIXED $clock
reset_property FIXED_ROUTE $clock
route_design -unroute -nets $clock
route_design
report_route_status -file route-status.rpt

set facts [open clock-pips.txt w]
foreach pip [get_pips -of_objects [get_nets pll_input]] {
    puts $facts $pip
}
close $facts
write_bitstream -bin_file cmt-clock.bit
