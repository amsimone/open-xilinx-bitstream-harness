# List every tile of a part with its grid position, clock region and sites: <part> <output file>.
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
lassign $argv part path
create_project -in_memory -part $part
set_property design_mode PinPlanning [current_fileset]
open_io_design
set out [open $path w]
foreach tile [get_tiles] {
    set sites {}
    foreach site [get_sites -quiet -of_objects $tile] {lappend sites "$site:[get_property SITE_TYPE $site]"}
    puts $out [join [list $tile [get_property TYPE $tile] [get_property GRID_POINT_X $tile] [get_property GRID_POINT_Y $tile] [get_clock_regions -quiet -of_objects $tile] [join $sites " "]] "\t"]
}
close $out
