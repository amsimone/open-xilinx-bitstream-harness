# Build the design of clock_bench.py, then write Vivado's own bitstream of every variant: -tclargs <settings.tcl> <output> <last>
lassign $argv table output last
read_verilog bench.v
read_xdc bench.xdc
synth_design -top bench -part xc7a35tcpg236-1
opt_design; place_design; route_design
report_timing_summary -file timing.txt
set out [open cells.tsv w]
foreach cell [get_cells {mmcm pll}] { puts $out "$cell\t[get_sites -of_objects $cell]\t[get_tiles -of_objects [get_sites -of_objects $cell]]" }
close $out
write_checkpoint -force base.dcp
write_bitstream -force base.bit
source $table
for {set variant 0} {$variant <= $last} {incr variant} {
    foreach {cell name value} $settings($variant) { if {[catch {set_property $name $value [get_cells $cell]} message]} { puts "NOT SET $variant $cell $name $value: $message" } }
    if {[catch {write_bitstream -force $output/twin-$variant.bit} message]} { puts "NO BITSTREAM $variant: $message" }
}
