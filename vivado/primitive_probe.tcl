# Implement probe.v of vivado/generate_primitive_probes.py in the current directory on Vivado's own placement and routes.
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
read_verilog probe.v
synth_design -top probe -part xc7a35tcpg236-1
set_property -dict {PACKAGE_PIN W5 IOSTANDARD LVCMOS33} [get_ports clk]
set_property -dict {PACKAGE_PIN V17 IOSTANDARD LVCMOS33} [get_ports data]
set_property -dict {PACKAGE_PIN U16 IOSTANDARD LVCMOS33} [get_ports led]
create_clock -period 10 [get_ports clk]
if {[file exists pins.xdc]} {read_xdc pins.xdc}
set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property BITSTREAM.GENERAL.COMPRESS FALSE [current_design]
set_property BITSTREAM.GENERAL.CRC DISABLE [current_design]
opt_design; place_design; route_design
report_route_status -file reference-route.rpt
set out [open reference-pips.tsv w]
foreach net [lsort [get_nets -hierarchical]] {
    foreach pip [lsort [get_pips -quiet -of_objects $net]] {puts $out "$net\t$pip"}
}
close $out
write_checkpoint -force reference.dcp
if {[llength [get_cells -quiet target]]} {report_property -all -file target.rpt [get_cells target]}
write_bitstream -force reference.bit
