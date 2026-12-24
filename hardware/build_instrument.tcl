# Build the design of ring_oscillators.py in its folder: base.dcp and base.bit.
read_verilog instrument.v
read_xdc instrument.xdc
synth_design -top instrument -part xc7a35tcpg236-1
opt_design; place_design; route_design
report_drc -file drc.txt
report_timing_summary -file timing.txt
write_checkpoint -force base.dcp
write_bitstream -force base.bit
