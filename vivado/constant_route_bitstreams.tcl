if {$argc != 0 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected the pinned Vivado and the input checkpoints in the current directory"
}
foreach label {control detour} {
    open_checkpoint "$label.dcp"
    if {[get_property PART [current_design]] ne "xc7a35tcpg236-1"} {error "Unexpected part"}
    report_route_status -file "$label-route-status.rpt"
    set output [open "$label-pips.txt" w]
    set nets [get_nets -hierarchical -filter {TYPE == POWER}]
    if {[llength $nets] == 0} {error "No power nets found"}
    foreach pip [lsort -unique [get_pips -of_objects $nets]] {puts $output $pip}
    close $output
    write_bitstream "$label.bit"
    close_design
}
