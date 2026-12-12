# Describe the Vivado routing choices for the nominated physical tiles.
if {$argc < 2} {
    error "Expected a routed checkpoint and at least one tile name"
}
open_checkpoint [lindex $argv 0]
set output [open vivado-pips.tsv w]
puts $output "tile\ttile_type\tpip\tdirectional"
foreach name [lrange $argv 1 end] {
    set tile [get_tiles -quiet $name]
    if {[llength $tile] != 1} {
        error "Expected one tile named $name"
    }
    set type [get_property TYPE $tile]
    set pips [lsort [get_pips -quiet -of_objects $tile]]
    foreach pip $pips directional [get_property IS_DIRECTIONAL $pips] {
        puts $output "$name\t$type\t$pip\t$directional"
    }
}
close $output
