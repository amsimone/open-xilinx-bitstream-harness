# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 1 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Unexpected Vivado"}
open_checkpoint [lindex $argv 0]
if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
set ram [get_cells -hierarchical -filter {REF_NAME == RAMB36E1}]
if {[llength $ram] != 1 || [get_property WRITE_WIDTH_B $ram] != 72} {error "Expected fixed SDP 72-bit write port"}
set write_enable [get_pins -quiet -of_objects $ram -filter {REF_PIN_NAME == "WEBWE[4]"}]
set reset [get_pins -quiet -of_objects $ram -filter {REF_PIN_NAME == RSTRAMARSTRAM}]
if {[llength $write_enable] != 1 || [llength $reset] != 1} {error "Expected the upper write enable and a routed reset input"}
set power [get_nets -of_objects $write_enable]
set data [get_nets -of_objects $reset]
if {[llength $power] != 1 || [get_property TYPE $power] ne "POWER" || [llength $data] != 1 || $data eq $power} {
    error "Expected a constant write-enable and independently routed reset"
}
proc snapshot {label} {
    set report [open "$label-pips.txt" w]
    foreach pip [lsort -unique [get_pips -of_objects [get_nets -hierarchical]]] {puts $report $pip}
    close $report
    report_route_status -file "$label-route-status.rpt"
}
snapshot baseline
route_design -unroute -nets $power
disconnect_net -net $power -objects $write_enable
connect_net -net $data -objects $write_enable
route_design -nets [concat $data $power]
snapshot dynamic
set report [open dynamic-selected-net.txt w]
foreach pip [lsort -unique [get_pips -of_objects $data]] {puts $report $pip}
close $report
write_checkpoint dynamic.dcp
