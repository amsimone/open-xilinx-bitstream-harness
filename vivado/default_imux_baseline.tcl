# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 1 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado and a routed Basys 3 checkpoint"
}
open_checkpoint [lindex $argv 0]
if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
set original_nets [get_nets -hierarchical -filter {TYPE != POWER && TYPE != GROUND}]
set original_routes [get_property ROUTE $original_nets]
set input [open choices.tsv r]
if {[gets $input] ne "label\ttile\tsite\tbel\tinit\timuxes"} {error "Unexpected VCC bank fixture table"}
set nets {}
set cells {}
set sites {}
while {[gets $input row] >= 0} {
    lassign [split $row \t] label tile site bel init muxes
    if {![dict exists $sites $site]} {
        if {[llength [get_cells -quiet -of_objects [get_sites $site]]]} {error "Test site already occupied: $site"}
        dict set sites $site 1
    }
    set lut [create_cell -reference LUT6 ${label}_lut]
    set pins {}
    for {set index 0} {$index < 6} {incr index} {
        lappend pins "I$index:A[expr {$index+1}]"
    }
    set_property -dict [list LOC $site BEL $bel LOCK_PINS $pins INIT "64'h$init" DONT_TOUCH TRUE] $lut
    dict set cells $label [list $lut $site $bel]
    if {![dict exists $nets $tile]} {
        set tie [create_cell -reference VCC ${tile}_supply_driver]
        set net [create_net ${tile}_supply]
        connect_net -net $net -objects [get_pins $tie/P]
        dict set nets $tile $net
    }
    connect_net -net [dict get $nets $tile] -objects [get_pins -of_objects $lut -filter {DIRECTION == IN}]
}
close $input
route_design -nets [dict values $nets]
if {[get_property ROUTE $original_nets] ne $original_routes} {error "An unrelated route changed"}
dict for {label record} $cells {
    lassign $record lut site bel
    set physical [get_property BEL $lut]
    if {[get_property LOC $lut] ne $site || ![string match "*.$bel" $physical]} {error "LUT $label moved"}
    for {set index 0} {$index < 6} {incr index} {
        set pin [get_bel_pins -of_objects [get_pins $lut/I$index]]
        set expected "A[expr {$index+1}]"
        if {[lindex [split $pin /] end] ne $expected} {error "LUT $label input $index moved to $pin"}
    }
}
set report [open active-pips.tsv w]
puts $report "tile\troute_status\tpip"
set constant_nets {}
dict for {label record} $cells {
    lassign $record lut site bel
    foreach net [get_nets -of_objects [get_pins -of_objects $lut -filter {DIRECTION == IN}]] {
        dict set constant_nets $net 1
    }
}
set handles [dict keys $constant_nets]
set statuses [lsort -unique [get_property ROUTE_STATUS $handles]]
if {$statuses ne {ROUTED}} {error "Unexpected constant route states: $statuses"}
set pips [lsort -unique [get_pips -of_objects $handles]]
dict for {tile net} $nets {
    set status [lindex $statuses 0]
    set local_pips [lsearch -all -inline $pips "$tile/*"]
    foreach pip $local_pips {puts $report [join [list $tile $status $pip] \t]}
}
close $report
report_route_status -file route-status.rpt
write_checkpoint baseline.dcp
write_bitstream baseline.bit
