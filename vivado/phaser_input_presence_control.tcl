# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 2 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado and both PHASER reference checkpoints"
}
proc snapshot {name} {
    set output [open "$name-pips.txt" w]
    foreach pip [lsort -unique [get_pips -quiet -of_objects [get_nets -hierarchical]]] {puts $output $pip}
    close $output
    report_route_status -file "$name-route.rpt"
}
foreach region {lower upper} checkpoint $argv {
    open_checkpoint $checkpoint
    if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
    set phaser [get_cells phaser]
    set buffer [get_cells region]
    set sample [get_cells sample]
    if {[get_property REF_NAME $phaser] ne "PHASER_IN_PHY" || [get_property REF_NAME $buffer] ne "BUFR" ||
        [get_property REF_NAME $sample] ne "FDRE"} {error "Unexpected PHASER fixture topology"}
    set remove_cells [list $phaser $buffer]
    set regional [get_nets -of_objects [get_pins sample/C]]
    set system [get_nets system_clock]
    set touched [concat [get_nets -quiet -of_objects [get_pins -of_objects $remove_cells]] $regional $system]
    set cells {}
    foreach cell [lsort [get_cells -hierarchical]] {
        if {$cell ni $remove_cells} {lappend cells $cell}
    }
    set other_nets {}
    foreach net [lsort [get_nets -hierarchical]] {
        if {$net ni $touched && ![string match *const* $net]} {lappend other_nets $net}
    }
    set placement [list [get_property LOC $cells] [get_property BEL $cells]]
    set routes [get_property ROUTE $other_nets]
    snapshot "$region-reference"
    disconnect_net -net $regional -objects [get_pins sample/C]
    connect_net -net $system -objects [get_pins sample/C]
    set_property DONT_TOUCH FALSE $remove_cells
    remove_cell $remove_cells
    route_design -preserve
    if {[list [get_property LOC $cells] [get_property BEL $cells]] ne $placement} {
        error "Unrelated placement changed"
    }
    set changes [open "$region-other-route-changes.tsv" w]
    puts $changes "net\tbefore\tafter"
    foreach net $other_nets before $routes after [get_property ROUTE $other_nets] {
        if {$before ne $after} {puts $changes "$net\t$before\t$after"}
    }
    close $changes
    snapshot "$region-removed"
    write_checkpoint "$region-removed.dcp"
    write_bitstream "$region-removed.bit"
    close_design
}
