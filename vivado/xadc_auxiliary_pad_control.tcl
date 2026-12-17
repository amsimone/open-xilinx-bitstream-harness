# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 3 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, routed checkpoint, auxiliary channel and pad selection"
}
lassign $argv checkpoint channel selected
if {![string is integer -strict $channel] || $channel < 0 || $channel > 15 || $selected ni {p n pn}} {
    error "Expected an auxiliary channel from 0 to 15 and a p, n, or pn pad selection"
}
open_checkpoint $checkpoint
if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected reference part"}
set output [open auxiliary-routes.tsv w]
puts $output "port\tpin\tbuffer\tbuffer_site\tstandard\tmonitor_pin\tnet\tpips\troute"
set remove_ports {}
set remove_cells {}
set remove_nets {}
set endpoints [dict create]
foreach side {p n} {
    set port [get_ports aux_$side]
    set pad_net [get_nets -of_objects $port]
    set buffer_pin [get_pins -leaf -of_objects $pad_net]
    set buffer [get_cells -of_objects $buffer_pin]
    set buffer_out [get_pins -of_objects $buffer -filter {DIRECTION == OUT}]
    set net [get_nets -of_objects $buffer_out]
    set input [get_pins -leaf -of_objects $net -filter {DIRECTION == IN}]
    if {[llength $buffer] != 1 || [get_property REF_NAME $buffer] ne "IBUF" || [llength $net] != 1 ||
        $input ne [format {monitor/VAUX%s[%d]} [string toupper $side] $channel]} {
        error "Unexpected XADC auxiliary input route for $port"
    }
    puts $output "$port\t[get_property PACKAGE_PIN $port]\t$buffer\t[get_property LOC $buffer]\t[get_property IOSTANDARD $port]\t$input\t$net\t[lsort -unique [get_pips -of_objects $net]]\t[get_property ROUTE $net]"
    if {[string first $side $selected] < 0} {continue}
    lappend remove_ports $port
    lappend remove_cells $buffer
    lappend remove_nets $pad_net $net
    dict set endpoints $pad_net [list $port $buffer_pin]
    dict set endpoints $net [list $buffer_out $input]
}
close $output
set cells {}
foreach cell [lsort [get_cells -hierarchical]] {
    if {$cell ni $remove_cells} {lappend cells $cell}
}
set nets {}
foreach net [lsort [get_nets -hierarchical]] {
    if {$net ni $remove_nets} {lappend nets $net}
}
set placement [list [get_property LOC $cells] [get_property BEL $cells]]
set routes [get_property ROUTE $nets]
dict for {net pins} $endpoints {
    disconnect_net -net $net -objects $pins
}
remove_cell $remove_cells
remove_port $remove_ports
remove_net $remove_nets
if {[lsort [get_nets -hierarchical]] ne $nets || [lsort [get_cells -hierarchical]] ne $cells ||
    [list [get_property LOC $cells] [get_property BEL $cells]] ne $placement || [get_property ROUTE $nets] ne $routes} {
    error "Unrelated placement or routing changed after auxiliary pad removal"
}
report_route_status -file route-status.rpt
write_checkpoint detached.dcp
write_bitstream detached.bit
