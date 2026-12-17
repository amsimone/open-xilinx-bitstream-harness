# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 1 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected the pinned Vivado and a routed Basys 3 checkpoint"
}
open_checkpoint [lindex $argv 0]
if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}

set pips [open pips.tsv w]
foreach pip [lsort -dictionary -unique [get_pips -of_objects [get_nets -hierarchical]]] {
    puts $pips $pip
}
close $pips

set cells [open cells.tsv w]
foreach cell [lsort -dictionary [get_cells -hierarchical]] {
    puts $cells [join [list $cell [get_property LOC $cell] [get_property BEL $cell] [get_property REF_NAME $cell]] "	"]
}
close $cells
