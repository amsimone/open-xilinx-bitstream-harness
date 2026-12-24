# List every block output that can reach given wires through pips: <part> <output> <tile type> <wire pattern> [<tile type> <wire pattern> ...].
# The search goes uphill over all pips without a limit, so a wire with an empty list has no driver on this part. "library" tells
# whether the primitive of the block has that pin in the library, which decides if a design can use it.
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
set part [lindex $argv 0]
create_project -in_memory -part $part
set_property design_mode PinPlanning [current_fileset]
open_io_design
set file [open [lindex $argv 1] w]
foreach {type pattern} [lrange $argv 2 end] {
    foreach tile [lsort [get_tiles -filter "TYPE == $type"]] {
        foreach wire [lsort -dictionary [get_wires $tile/* -filter "NAME =~ */$pattern"]] {
            array unset seen
            set wave [get_nodes -quiet -of_objects $wire]
            set drivers {}
            set count 0
            while {[llength $wave]} {
                set next {}
                foreach node $wave {
                    if {[info exists seen($node)]} continue
                    set seen($node) 1
                    incr count
                    foreach pin [get_site_pins -quiet -of_objects $node -filter {DIRECTION == OUT}] {lappend drivers $pin}
                    foreach up [get_nodes -quiet -uphill -of_objects $node] {if {![info exists seen($up)]} {lappend next $up}}
                }
                set wave $next
            }
            puts $file "$wire\t$count\t[lsort -unique $drivers]"
        }
    }
}
close $file
