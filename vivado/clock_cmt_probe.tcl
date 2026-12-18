# Load the replay's global clock through a BUFHCE into a PLL to record the clock spine topology.
# The optional target is a PLLE2_ADV site, an HCLK_CMT tile (its region's PLL), or 0 or 1 for the Basys 3 right-hand PLLs PLLE2_ADV_X1Y0 and
# PLLE2_ADV_X1Y1. The default is PLLE2_ADV_X1Y0, or the first PLL site on parts without it. The BUFHCE is the first one in the PLL's clock region
# on the same side, which is BUFHCE_X1Y0 or BUFHCE_X1Y12 on the Basys 3.
if {$argc ni {1 2}} {
    error "Expected a Vivado replay DCP and an optional PLLE2_ADV site"
}
lassign $argv checkpoint target
open_checkpoint $checkpoint
set primary [get_cells -hierarchical -filter {REF_NAME == BUFGCTRL}]
if {[llength $primary] != 1 || ![regexp {^BUFGCTRL_X0Y([0-9]+)$} [get_property LOC $primary] -> gclk]} {
    error "Expected one global clock buffer at a BUFGCTRL_X0Y<n> site"
}
# An HCLK_CMT tile as the target selects the PLL in that tile's clock region.
if {[string match HCLK_CMT* $target]} {
    set target [lindex [lsort -dictionary [get_sites -filter {SITE_TYPE == PLLE2_ADV} \
        -of_objects [get_clock_regions -of_objects [get_tiles $target]]]] 0]
}
if {$target eq {}} {
    set target [expr {[llength [get_sites -quiet PLLE2_ADV_X1Y0]] ? "PLLE2_ADV_X1Y0" :
        [lindex [lsort -dictionary [get_sites -filter {SITE_TYPE == PLLE2_ADV}]] 0]}]
} elseif {$target in {0 1}} {
    set target "PLLE2_ADV_X1Y$target"
}
set pll_site_object [get_sites -quiet $target]
if {[llength $pll_site_object] != 1 || [get_property SITE_TYPE $pll_site_object] ne "PLLE2_ADV"} {
    error "Unknown PLLE2_ADV site $target"
}
regexp {^PLLE2_ADV_X([0-9]+)Y} $target -> side
set pll_region [get_clock_regions -of_objects $pll_site_object]
set bufh [lindex [lsort -dictionary [get_sites -filter "SITE_TYPE == BUFHCE && NAME =~ BUFHCE_X${side}Y*" \
    -of_objects $pll_region]] 0]
# Single-column parts (XC7Z010) number their only PLL X0 although it sits on the right of the spine:
# fall back to the region's BUFHCE column nearest the CMT, the one with the highest X there.
if {$bufh eq {}} {
    set bufh [lindex [lsort -dictionary [get_sites -filter "SITE_TYPE == BUFHCE" -of_objects $pll_region]] end]
    regexp {^BUFHCE_X([0-9]+)Y} $bufh -> bufh_side
    set bufh [lindex [lsort -dictionary [get_sites -filter "SITE_TYPE == BUFHCE && NAME =~ BUFHCE_X${bufh_side}Y*" \
        -of_objects $pll_region]] 0]
}
if {$bufh eq {}} {error "No BUFHCE beside $target in $pll_region"}
puts "Global clock GCLK$gclk, PLL $target in $pll_region, BUFHCE $bufh"
set spine [open clock-spine.tsv w]
puts $spine "tile\tclock_region\ttop_node\tbottom_node\ttop_wire_count\tbottom_wire_count\tgclk"
foreach tile [lsort -dictionary [get_tiles -filter {TYPE == CLK_BUFG_REBUF}]] {
    set region [get_clock_regions -quiet -of_objects $tile]
    set top [get_nodes -quiet -of_objects [get_wires -quiet "$tile/CLK_BUFG_REBUF_R_CK_GCLK${gclk}_TOP"]]
    set bottom [get_nodes -quiet -of_objects [get_wires -quiet "$tile/CLK_BUFG_REBUF_R_CK_GCLK${gclk}_BOT"]]
    puts $spine "$tile\t$region\t$top\t$bottom\t[llength [get_wires -of_objects $top]]\t[llength [get_wires -of_objects $bottom]]\t$gclk"
}
close $spine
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
place_cell [list regional_clock "$bufh/BUFHCE" regional_pll "$target/PLLE2_ADV"]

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
