# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 1 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Unexpected Vivado"}
open_checkpoint [lindex $argv 0]
if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
set report [open topology.tsv w]
puts $report "tile\tdestination\tsite_pins\tdownhill_pips"
foreach tile [lsort [get_tiles {INT_L_X* INT_R_X*}]] {
    set sink [expr {[string match {INT_L_X*} $tile] ? "FAN_L1" : "FAN1"}]
    set wire [get_wires "$tile/$sink"]
    set node [get_nodes -of_objects $wire]
    if {[llength $wire] != 1 || [llength $node] != 1} {error "Missing node for $tile/$sink"}
    set pips {}
    foreach member [get_wires -of_objects $node] {
        lappend pips {*}[get_pips -downhill -quiet -of_objects [get_wires $member]]
    }
    puts $report [join [list $tile $sink [llength [get_site_pins -quiet -of_objects $node]] [llength [lsort -unique $pips]]] \t]
}
close $report
