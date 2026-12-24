# Implement probe.v with pins.xdc in the current directory for XC7_PART (default: the Basys 3 part), and record where
# every cell was placed. The designs come from generate_hard_block_probes.py.
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
set part [expr {[info exists env(XC7_PART)] ? $env(XC7_PART) : "xc7a35tcpg236-1"}]
read_verilog probe.v
synth_design -top probe -part $part
read_xdc pins.xdc
if {[string match xc7a* $part]} {
    set_property CFGBVS VCCO [current_design]
    set_property CONFIG_VOLTAGE 3.3 [current_design]
}
set_property BITSTREAM.GENERAL.COMPRESS FALSE [current_design]
set_property BITSTREAM.GENERAL.CRC DISABLE [current_design]
opt_design; place_design; route_design
report_route_status -file reference-route.rpt
set out [open reference-pips.tsv w]
foreach net [lsort [get_nets -hierarchical]] {
    foreach pip [lsort [get_pips -quiet -of_objects $net]] {puts $out "$net\t$pip"}
}
close $out
set out [open reference-cells.tsv w]
foreach cell [lsort [get_cells -hierarchical -filter {IS_PRIMITIVE && LOC != ""}]] {
    puts $out "$cell\t[get_property REF_NAME $cell]\t[get_property LOC $cell]\t[get_property BEL $cell]"
}
close $out
write_checkpoint -force reference.dcp
write_bitstream -force reference.bit
