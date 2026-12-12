# Reimplement the physical netlist and constraints exported by FASM2BELs.
read_verilog replay.v
synth_design -top replay -part xc7a35tcpg236-1
source replay.tcl
create_clock -period 10.0 [get_ports clk]
set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property BITSTREAM.GENERAL.COMPRESS FALSE [current_design]
set_property BITSTREAM.GENERAL.CRC DISABLE [current_design]
set_property BITSTREAM.SEU.ESSENTIALBITS NO [current_design]
place_design
route_design
report_route_status -file route-status.rpt
report_timing_summary -file timing.rpt
write_checkpoint replay.dcp
write_bitstream -bin_file replay.bit
