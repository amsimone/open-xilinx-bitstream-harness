# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 2 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, a routed output fixture, and a case table"
}
lassign $argv checkpoint cases
open_checkpoint $checkpoint
if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
set ports [lsort [get_ports {positive[*] negative[*]}]]
if {[llength $ports] != 8} {error "Expected four differential output pairs"}

proc output_layout {} {
    set cells [lsort [get_cells -hierarchical]]
    set nets [lsort [get_nets -hierarchical]]
    return [list [get_property REF_NAME $cells] [get_property LOC $cells] [get_property BEL $cells] \
                 [get_property ROUTE $nets]]
}

set layout [output_layout]
set pins [get_property PACKAGE_PIN $ports]
set input [open $cases r]
if {[gets $input] ne "case\tmode0\tmode1\tmode2\tmode3"} {error "Unexpected differential output plan"}
while {[gets $input line] >= 0} {
    lassign [split $line "\t"] name m0 m1 m2 m3
    set modes [list $m0 $m1 $m2 $m3]
    if {![regexp {^[a-z0-9_-]+$} $name] || [llength [lsort -unique $modes]] > 2} {
        error "Invalid case name or number of output standards at $name"
    }
    set index 0
    foreach mode $modes {
        set pair [get_ports [list [format {positive[%d]} $index] [format {negative[%d]} $index]]]
        if {[llength $pair] != 2} {error "Missing differential output pair $index"}
        set_property IOSTANDARD $mode $pair
        if {[get_property IOSTANDARD $pair] ne [list $mode $mode]} {error "Incorrect output setting on pair $index"}
        incr index
    }
    if {[output_layout] ne $layout || [get_property PACKAGE_PIN $ports] ne $pins} {
        error "Physical output layout changed at $name"
    }
    write_bitstream "$name.bit"
    if {[output_layout] ne $layout || [get_property PACKAGE_PIN $ports] ne $pins} {
        error "Physical output layout changed during bitstream generation at $name"
    }
}
close $input
