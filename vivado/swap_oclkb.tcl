# Write a routed design twice, the second time with every ILOGIC OCLKB pin on its other source: <checkpoint> <folder> <python>
lassign $argv checkpoint out python
open_checkpoint $checkpoint
set_property SEVERITY {Warning} [get_drc_checks]
proc report {name} {
    global out
    set file [open $out/$name.tsv w]
    foreach pip [get_pips -of_objects [get_nets -hierarchical] -filter {NAME =~ *IOI_OCLK* || NAME =~ *_OCLKB}] {puts $file $pip}
    close $file
}
file mkdir $out
write_bitstream -force $out/before.bit
report before
set file [open $out/routes.txt w]
foreach net [lsort -unique [get_nets -top_net_of_hierarchical_group -segments -of_objects [get_pips -of_objects [get_nets -hierarchical] -filter {NAME =~ *ILOGIC*_OCLKB}] -filter {TYPE != POWER && TYPE != GROUND}]] {puts $file "$net\t[string trim [get_property ROUTE $net]]"}
close $file
puts [exec env -u PYTHONHOME -u PYTHONPATH -u LD_LIBRARY_PATH $python [file dirname [file normalize [info script]]]/swap_oclkb.py $out/routes.txt $out/swapped.txt]
set file [open $out/swapped.txt]
foreach line [split [string trim [read $file]] \n] {
    lassign [split $line \t] net route
    set_property ROUTE [string trim [string range $route 1 end-1]] [get_nets $net]
    puts "STATUS $net [get_property ROUTE_STATUS [get_nets $net]]"
}
close $file
report after
write_bitstream -force $out/after.bit
