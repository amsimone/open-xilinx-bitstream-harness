# Usage: precyinit_variant_build.tcl <variant c0|c1|ax|cin> <part 0-7> <any placed Basys 3 checkpoint, for the site list>: place a CARRY4 at
# every slice of the columns of one parity (part % 2) in a quarter of the slice columns (part / 2), so that routing is
# not congested and carry chains stay whole (see precyinit_variant_probe.py).
lassign $argv variant part checkpoint
set here [file dirname [file normalize [info script]]]
set quarter [expr {$part / 2}]
set parity [expr {$part % 2}]
open_checkpoint $checkpoint
set all [lsort -dictionary [get_sites -filter {SITE_TYPE == SLICEL || SITE_TYPE == SLICEM}]]
set xs [lsort -integer -unique [lmap s $all {regsub {SLICE_X(\d+)Y\d+} $s {\1}}]]
set per [expr {([llength $xs] + 3) / 4}]
set mine [lrange $xs [expr {$quarter * $per}] [expr {($quarter + 1) * $per - 1}]]
set sites [lmap s $all {set x [regsub {SLICE_X(\d+)Y\d+} $s {\1}]; if {[lsearch -exact -integer $mine $x] >= 0 && $x % 2 == $parity} {set s} else continue}]
set n [llength $sites]
close_design
set out [open sites-$variant-$part.txt w]
puts $out [join $sites \n]
close $out
puts "SLICES $n of [llength $all]"
exec python3 $here/precyinit_variant_probe.py $variant sites-$variant-$part.txt used-$variant-$part.txt > precyinit-$variant-$part.v
read_verilog precyinit-$variant-$part.v
read_xdc $here/basys3.xdc
synth_design -top precyinit_probe -part xc7a35tcpg236-1 -flatten_hierarchy rebuilt
opt_design
place_design
route_design
set out [open $variant-$part-cells.txt w]
foreach c [get_cells -hierarchical -filter {REF_NAME == CARRY4}] {puts $out "$c [get_property LOC $c] [get_property BEL $c]"}
close $out
set_property SEVERITY {Warning} [get_drc_checks {NSTD-1 UCIO-1}]
write_bitstream -force $variant-$part.bit
