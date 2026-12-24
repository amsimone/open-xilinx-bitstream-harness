# Implement design.v in the current folder and export what the bitstream should show: <part>.
#   pips.tsv     net, pip
#   cells.tsv    cell, primitive, BEL, site, tile, and name=value for every property of the primitive
#   pins.tsv     cell, logical pin, physical BEL pin (LUTs only)
#   sitepips.tsv site, its used site pips
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
set part [lindex $argv 0]
if {![file exists routed.dcp]} {
    read_verilog design.v
    synth_design -top top -part $part -flatten_hierarchy none
    create_clock -period 40 [get_pins startup/CFGMCLK]
    set_property SEVERITY {Warning} [get_drc_checks]
    if {[file exists regions.tcl]} {source regions.tcl}
    opt_design; place_design; route_design
    write_checkpoint -force routed.dcp
} else {open_checkpoint routed.dcp}
report_route_status -file route.rpt
set out [open pips.tsv w]
foreach net [get_nets -hierarchical -top_net_of_hierarchical_group -segments] {foreach pip [get_pips -quiet -of_objects $net] {puts $out "$net\t$pip"}}
close $out
set out [open cells.tsv w]; set pins [open pins.tsv w]
foreach cell [get_cells -hierarchical -filter {IS_PRIMITIVE && LOC != ""}] {
    set fields [list $cell [get_property REF_NAME $cell] [get_property BEL $cell] [get_property LOC $cell] [get_tiles -of_objects [get_sites [get_property LOC $cell]]]]
    foreach name [list_property $cell -regexp {^(INIT.*|SRVAL.*|IS_.*_INVERTED|.*REG.*|.*WIDTH.*|WRITE_MODE.*|CARRY_TYPE|MASK|PATTERN|RND|SEL_.*|USE_.*|AUTORESET.*|XORSIMD|.*MULTSEL|SLEEP_ASYNC|CLOCK_DOMAINS|BWE_MODE.*|RST_MODE.*|EN_.*|CASCADE.*|SIM_.*|CE_TYPE.*)$}] {lappend fields "$name=[get_property $name $cell]"}
    puts $out [join $fields "\t"]
    if {[string match LUT* [get_property REF_NAME $cell]] || [string match SRL* [get_property REF_NAME $cell]] || [string match RAM*E [get_property REF_NAME $cell]] || [string match RAM*32 [get_property REF_NAME $cell]]} {
        foreach pin [get_pins -of_objects $cell] {puts $pins "$cell\t[get_property REF_PIN_NAME $pin]\t[get_bel_pins -quiet -of_objects $pin]"}
    }
}
close $out; close $pins
set out [open sitepips.tsv w]
foreach site [get_sites -filter IS_USED] {puts $out "$site\t[get_site_pips -quiet -of_objects $site -filter IS_USED]"}
close $out
write_bitstream -force -logic_location_file design.bit
