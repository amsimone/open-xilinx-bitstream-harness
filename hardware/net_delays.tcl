# Write every routed net as a tree with Vivado's delays: -tclargs <design.dcp> <output.tsv> [most nets]
#   N  net
#   P  node before  node after  pip
#   S  node of the site pin  cell pin  slow max  slow min  fast max  fast min   (ps)
lassign $argv checkpoint output most
if {$most eq ""} { set most 1000000 }
open_checkpoint $checkpoint
set out [open $output w]
set count 0
foreach net [get_nets -hierarchical -top_net_of_hierarchical_group -filter {TYPE == SIGNAL && ROUTE_STATUS == ROUTED}] {
    if {[incr count] > $most} { break }
    set pips [get_pips -quiet -of_objects $net]
    if {[llength $pips] == 0} { continue }
    puts $out "N\t$net"
    foreach pip $pips {
        set ends [get_nodes -quiet -of_objects $pip -uphill]
        set next [get_nodes -quiet -of_objects $pip -downhill]
        puts $out "P\t$ends\t$next\t$pip"
    }
    foreach delay [get_net_delays -quiet -interconnect_only -of_objects $net] {
        set pin [get_property TO_PIN $delay]
        set site [get_site_pins -quiet -of_objects [get_pins -quiet $pin]]
        if {[llength $site] != 1} { continue }
        puts $out "S\t[get_nodes -quiet -of_objects $site]\t$pin\t[get_property SLOW_MAX $delay]\t[get_property SLOW_MIN $delay]\t[get_property FAST_MAX $delay]\t[get_property FAST_MIN $delay]"
    }
}
close $out
puts "NETS $count"
