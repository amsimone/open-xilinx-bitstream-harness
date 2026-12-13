if {$argc ni {2 3} || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, replay checkpoint, output label and optional driver pins"
}
lassign $argv checkpoint label drivers
if {![regexp {^[a-zA-Z0-9_-]+$} $label]} {error "Unexpected output label"}
open_checkpoint $checkpoint
if {[get_property PART [current_design]] ne "xc7a35tcpg236-1"} {error "Unexpected part"}
report_route_status -file "$label-route-status.rpt"
if {$drivers eq {}} {
    set nets [get_nets -hierarchical]
} else {
    set input [open $drivers r]
    set nets {}
    while {[gets $input driver] >= 0} {
        set pin [get_pins -quiet $driver]
        if {[llength $pin] != 1} {error "Expected one replay pin for $driver"}
        lappend nets {*}[get_nets -of_objects $pin]
    }
    close $input
    set nets [lsort -unique $nets]
    if {![llength $nets]} {error "No selected replay nets"}
}
set report [open "$label-active-pips.txt" w]
set pips [get_pips -of_objects $nets -filter {NAME =~ "*FAN_ALT*->>FAN*" || NAME =~ "*BYP_ALT*->>BYP*"}]
foreach pip [lsort -unique $pips] {
    if {[regexp {^INT_[LR]_X[0-9]+Y[0-9]+/INT_[LR]\.(FAN|BYP)_ALT([0-7])->>\1(?:_L)?\2$} $pip]} {puts $report $pip}
}
close $report
write_bitstream "$label-replay.bit"
