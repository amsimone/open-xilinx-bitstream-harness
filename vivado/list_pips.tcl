# List "tile_type destination source is_pseudo" for every pip of one tile of each type: <part> <output>. A reversible pip gives two lines.
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
lassign $argv part output
create_project -in_memory -part $part
set_property design_mode PinPlanning [current_fileset]
open_io_design
set file [open $output w]
foreach type [lsort -unique [get_property TYPE [get_tiles]]] {
    array unset lines
    foreach tile [lrange [get_tiles -filter "TYPE == $type"] 0 2] {
        foreach pip [get_pips -quiet -of_objects $tile] {
            if {![regexp {\.(\w+?)(<<)?-+>+(\w+)$} $pip - source both target]} {error "unread pip $pip"}
            set pseudo [get_property IS_PSEUDO $pip]
            set lines($type\ $target\ $source\ $pseudo) 1
            if {$both ne ""} {set lines($type\ $source\ $target\ $pseudo) 1}
        }
    }
    foreach line [lsort [array names lines]] {puts $file $line}
}
close $file
