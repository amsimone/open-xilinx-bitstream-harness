# Build the board-independent seed fixture for one target part.
# Usage: vivado -mode batch -source target_seed_bitstreams.tcl -tclargs <part> <ultrascale 0|1> <out_dir>
lassign $argv part ultrascale out_dir
file mkdir $out_dir
set here [file dirname [file normalize [info script]]]
read_verilog [file join $here target_seed_fixture.v]
synth_design -top top -part $part -generic ULTRASCALE=$ultrascale
opt_design
place_design
route_design
report_utilization -file [file join $out_dir utilization.rpt]
report_drc -file [file join $out_dir drc.rpt]
write_checkpoint -force [file join $out_dir routed.dcp]
write_bitstream -force -logic_location_file [file join $out_dir design.bit]
