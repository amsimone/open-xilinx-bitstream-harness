# Implement one design of vivado/verify_bufmr_inputs.py on Vivado's own routes.
# Arguments: column, region, FABRIC (0 to 3, one bit per BUFMR), MRCC pad of BUFMR 0, MRCC pad of BUFMR 1.
if {$argc != 5 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
lassign $argv column region fabric pad0 pad1
read_verilog [file join [file dirname [file normalize [info script]]] bufmr_input_probe.v]
synth_design -top bufmr_input_probe -part xc7a35tcpg236-1 -generic FABRIC=2'd$fabric
foreach i {0 1} pad [list $pad0 $pad1] {
    set_property LOC BUFMRCE_X${column}Y[expr {2 * $region + $i}] [get_cells "path\[$i\].multi_buffer"]
    set_property LOC BUFR_X${column}Y[expr {4 * $region + $i}] [get_cells "path\[$i\].region"]
    set_property PACKAGE_PIN $pad [get_ports pad\[$i\]]
    if {$fabric >> $i & 1} {
        set_property CLOCK_DEDICATED_ROUTE FALSE [get_nets -of_objects [get_pins "path\[$i\].multi_buffer/I"]]
    }
}
set_property IOSTANDARD LVCMOS33 [get_ports]
set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property BITSTREAM.GENERAL.COMPRESS FALSE [current_design]
set_property BITSTREAM.GENERAL.CRC DISABLE [current_design]
set_property SEVERITY Warning [get_drc_checks UCIO-1]
opt_design; place_design; route_design
report_route_status -file reference-route.rpt
set out [open reference-pips.tsv w]
foreach net [lsort [get_nets -hierarchical]] {
    foreach pip [lsort [get_pips -quiet -of_objects $net]] {puts $out "$net\t$pip"}
}
close $out
write_checkpoint -force reference.dcp
write_bitstream -force reference.bit
