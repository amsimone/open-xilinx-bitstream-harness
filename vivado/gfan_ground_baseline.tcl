# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 1 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado and a routed Basys 3 checkpoint"
}
open_checkpoint [lindex $argv 0]
if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
set input [open choices.tsv r]
if {[gets $input] ne "label\ttile\tsite\tgf\tpin"} {error "Unexpected ground fixture table"}
set nets {}
while {[gets $input row] >= 0} {
    lassign [split $row \t] label tile site mux pin
    if {[llength [get_cells -quiet -of_objects [get_sites $site]]]} {error "Test site already occupied: $site"}
    set tie [create_cell -reference GND ${label}_ground]
    set lut [create_cell -reference LUT1 ${label}_lut]
    set_property -dict [list LOC $site BEL A6LUT LOCK_PINS "I0:$pin" INIT "2'h2" DONT_TOUCH TRUE] $lut
    set net [create_net ${label}_data]
    connect_net -net $net -objects [list [get_pins $tie/G] [get_pins $lut/I0]]
    lappend nets $net
}
close $input
if {[llength $nets] != 3} {error "Expected three ground-fed LUT inputs"}
route_design -nets $nets
set report [open active-ground-pips.txt w]
foreach pip [lsort -unique [get_pips -of_objects $nets]] {puts $report $pip}
close $report
report_route_status -file baseline-route.rpt
write_checkpoint baseline.dcp
write_bitstream baseline.bit
