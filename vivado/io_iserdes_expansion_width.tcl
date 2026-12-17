# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 1 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected the pinned Vivado and an ISERDES expansion checkpoint"
}
open_checkpoint [lindex $argv 0]
if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
set members [get_cells -hierarchical -filter {REF_NAME == ISERDESE2}]
if {[llength $members] != 2 || [lsort [get_property SERDES_MODE $members]] ne {MASTER SLAVE} ||
        [get_property DATA_WIDTH $members] ne {10 10}} {error "Unexpected ISERDES expansion configuration"}
set clocks [get_cells -hierarchical -filter {REF_NAME == MMCME2_ADV || REF_NAME == MMCME2_BASE}]
if {[llength $clocks] != 1 || [get_property CLKOUT1_DIVIDE $clocks] != 50} {error "Unexpected MMCM clock divider"}
set cells [lsort [get_cells -hierarchical]]
set nets [lsort [get_nets -hierarchical]]
set locations [get_property LOC $cells]
set bels [get_property BEL $cells]
set routes [get_property ROUTE $nets]
set out [open effective.tsv w]
puts $out "member\tmode\tsite\tbel"
foreach member $members {
    puts $out [join [list $member [get_property SERDES_MODE $member] [get_property LOC $member] [get_property BEL $member]] \t]
}
close $out
for {set i 1} {$i <= 2} {incr i} {
    set input [get_nets -of_objects [get_pins "slave/SHIFTIN$i"]]
    set output [get_nets -of_objects [get_pins "master/SHIFTOUT$i"]]
    if {$input ne $output || [llength $input] != 1} {error "Missing the cascade link $i"}
}
set_property DATA_WIDTH 14 $members
set_property CLKOUT1_DIVIDE 70 $clocks
if {[get_property DATA_WIDTH $members] ne {14 14} || [get_property CLKOUT1_DIVIDE $clocks] != 70 ||
        $locations ne [get_property LOC $cells] || $bels ne [get_property BEL $cells] ||
        $routes ne [get_property ROUTE $nets]} {error "The width or divider change altered the fixed routes or locations"}
report_route_status -file ddr14-route.rpt
write_bitstream ddr14.bit
