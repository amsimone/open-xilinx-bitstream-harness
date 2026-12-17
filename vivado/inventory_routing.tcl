# Describe the Vivado routing choices for the nominated physical tiles.
# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
set native_properties [expr {[lindex $argv 1] eq "--native-properties"}]
set first_tile [expr {1 + $native_properties}]
if {$argc <= $first_tile} {
    error "Expected a routed checkpoint, optional --native-properties, and at least one tile name"
}
open_checkpoint [lindex $argv 0]
if {$native_properties && ([version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]] ||
        [get_property PART [current_design]] ne [xc7_part])} {
    error "Unexpected tool or part for the native property inventory"
}
set output [open vivado-pips.tsv w]
set header "tile\ttile_type\tpip\tdirectional"
if {$native_properties} {append header "\tpseudo\troute_through"}
puts $output $header
foreach name [lrange $argv $first_tile end] {
    set tile [get_tiles -quiet $name]
    if {[llength $tile] != 1} {
        error "Expected one tile named $name"
    }
    set type [get_property TYPE $tile]
    set pips [lsort [get_pips -quiet -of_objects $tile]]
    if {$native_properties} {
        set available [list_property [lindex $pips 0]]
        set through [lrepeat [llength $pips] {}]
        foreach prop {IS_ROUTE_THRU IS_ROUTE_THROUGH} {
            if {$prop in $available} {set through [get_property $prop $pips]; break}
        }
        foreach pip $pips directional [get_property IS_DIRECTIONAL $pips] pseudo [get_property IS_PSEUDO $pips] route_through $through {
            puts $output [join [list $name $type $pip $directional $pseudo $route_through] \t]
        }
    } else {
        foreach pip $pips directional [get_property IS_DIRECTIONAL $pips] {
            puts $output "$name\t$type\t$pip\t$directional"
        }
    }
}
close $output
