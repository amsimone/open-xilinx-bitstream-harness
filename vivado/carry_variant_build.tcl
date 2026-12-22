# Usage: carry_variant_build.tcl <variant o5|ax> <part 0-7> <any placed Basys 3 checkpoint, for the site list>: place one CARRY4 per slice in a quarter of the slice columns (part / 2),
# on the rows whose parity is part % 2, so that routing is not congested.
lassign $argv variant part checkpoint
set here [file dirname [file normalize [info script]]]
set quarter [expr {$part / 2}]
set parity [expr {$part % 2}]
open_checkpoint $checkpoint
set all [lsort -dictionary [get_sites -filter {SITE_TYPE == SLICEL || SITE_TYPE == SLICEM}]]
set xs [lsort -integer -unique [lmap s $all {regsub {SLICE_X(\d+)Y\d+} $s {\1}}]]
set per [expr {([llength $xs] + 3) / 4}]
set mine [lrange $xs [expr {$quarter * $per}] [expr {($quarter + 1) * $per - 1}]]
set sites [lmap s $all {if {[lsearch -exact -integer $mine [regsub {SLICE_X(\d+)Y\d+} $s {\1}]] >= 0 && [regsub {SLICE_X\d+Y(\d+)} $s {\1}] % 2 == $parity} {set s} else continue}]
set n [llength $sites]
close_design
puts "SLICES $n of [llength $all]"
exec python3 $here/carry_variant_probe.py $variant $n > carry-$variant-$part.v
read_verilog carry-$variant-$part.v
read_xdc $here/basys3.xdc
synth_design -top carry_probe -part xc7a35tcpg236-1 -flatten_hierarchy rebuilt
for {set k 0} {$k < $n} {incr k} {set_property LOC [lindex $sites $k] [get_cells "s\[$k\].unit"]}
opt_design
place_design
route_design
set out [open $variant-$part-cells.txt w]
foreach c [get_cells -hierarchical -filter {REF_NAME == CARRY4}] {puts $out "$c [get_property LOC $c]"}
close $out
set_property SEVERITY {Warning} [get_drc_checks {NSTD-1 UCIO-1}]
write_bitstream -force $variant-$part.bit
