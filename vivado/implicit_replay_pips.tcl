# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc ni {2 3} || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, replay checkpoint, output label and optional driver pins"
}
lassign $argv checkpoint label drivers
if {![regexp {^[a-zA-Z0-9_-]+$} $label]} {error "Unexpected output label"}
open_checkpoint $checkpoint
if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
report_route_status -file "$label-route-status.rpt"
set filter {NAME =~ "*FAN_ALT*->>FAN*" || NAME =~ "*BYP_ALT*->>BYP*"}
if {$drivers eq {}} {
    set pips [get_pips -of_objects [get_nets -hierarchical] -filter $filter]
} else {
    set input [open $drivers r]
    set pips {}
    while {[gets $input driver] >= 0} {
        set pin [get_pins -quiet $driver]
        if {[llength $pin] != 1} {error "Expected one replay pin for $driver"}
        set net [get_nets -of_objects $pin]
        if {[llength $net] != 1} {error "Expected one replay net for $driver"}
        lappend pips {*}[get_pips -of_objects $net -filter $filter]
    }
    close $input
    if {![llength $pips]} {error "No implicit terminal PIPs on the selected replay nets"}
}
set report [open "$label-active-pips.txt" w]
foreach pip [lsort -unique $pips] {
    if {[regexp {^INT_[LR]_X[0-9]+Y[0-9]+/INT_[LR]\.(FAN|BYP)_ALT([0-7])->>\1(?:_L)?\2$} $pip]} {puts $report $pip}
}
close $report
write_bitstream "$label-replay.bit"
