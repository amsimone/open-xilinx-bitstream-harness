# Write one ICAPE2 bitstream per site for a part of any 7-series family. Pads stay unconstrained.
if {$argc != 1 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado and a part"}
set part [lindex $argv 0]
read_verilog [file join [file dirname [file normalize [info script]]] icap_family_probe.v]
synth_design -top icap_family_probe -part $part
set_property IOSTANDARD LVCMOS18 [get_ports *]
set_property SEVERITY Warning [get_drc_checks {UCIO-1 NSTD-1}]
set_property BITSTREAM.GENERAL.CRC DISABLE [current_design]
foreach site {ICAP_X0Y0 ICAP_X0Y1} {
    place_design -unplace
    set_property LOC $site [get_cells icap]
    place_design
    route_design
    if {[get_property LOC [get_cells icap]] ne $site} {error "The ICAP moved"}
    report_route_status -file $site-route.rpt
    write_bitstream $site.bit
}
