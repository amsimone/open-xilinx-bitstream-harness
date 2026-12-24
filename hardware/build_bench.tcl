# Build the design of block_bench.py in its folder: base.dcp, base.bit and cells.tsv with the site of every block under test.
read_verilog bench.v
read_xdc bench.xdc
synth_design -top bench -part xc7a35tcpg236-1
opt_design; place_design; route_design
report_drc -file drc.txt
report_timing_summary -file timing.txt
set out [open cells.tsv w]
foreach cell [get_cells {dsp dsp2 ram36 ram18 wide36 fifo36 fifo18 sync36 sync18 in_fifo out_fifo shift}] { puts $out "$cell\t[get_sites -of_objects $cell]\t[get_tiles -of_objects [get_sites -of_objects $cell]]" }
close $out
write_checkpoint -force base.dcp
# The nets stay on pins that some settings make pointless.
set_property SEVERITY Warning [get_drc_checks REQP-*]
write_bitstream -force base.bit
