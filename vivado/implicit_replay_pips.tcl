if {$argc != 2 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected the pinned Vivado, replay checkpoint and output label"
}
lassign $argv checkpoint label
if {![regexp {^[a-zA-Z0-9_-]+$} $label]} {error "Unexpected output label"}
open_checkpoint $checkpoint
if {[get_property PART [current_design]] ne "xc7a35tcpg236-1"} {error "Unexpected part"}
report_route_status -file "$label-route-status.rpt"
set report [open "$label-active-pips.txt" w]
foreach pip [lsort -unique [get_pips -of_objects [get_nets -hierarchical]]] {
    if {[regexp {^INT_[LR]_X[0-9]+Y[0-9]+/INT_[LR]\.(FAN|BYP)_ALT([0-7])->>\1(?:_L)?\2$} $pip]} {puts $report $pip}
}
close $report
write_bitstream "$label-replay.bit"
