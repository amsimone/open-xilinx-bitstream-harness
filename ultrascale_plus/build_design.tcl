# Implement design.v in the current folder and export what the bitstream should show: <part>.
#   pips.tsv     net, pip
#   cells.tsv    cell, primitive, BEL, site, tile, and name=value for every property of the primitive
#   pins.tsv     cell, logical pin, physical BEL pin (LUTs only)
#   blockpins.tsv block, input pin, constant or open
#   clockdelays.tsv tile, output wire and delay number of every clock buffer with a programmable delay, from the ROUTE text of the nets
#   sitepips.tsv site, its used site pips
#   clockwires.tsv net, wire, node, for every node of a clock net with wires in clock tiles, whether or not a pip of that tile uses it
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
} else {
    open_checkpoint routed.dcp
    set_property SEVERITY {Warning} [get_drc_checks]
}
report_route_status -file route.rpt
set out [open pips.tsv w]
foreach net [get_nets -hierarchical -top_net_of_hierarchical_group -segments] {foreach pip [get_pips -quiet -of_objects $net] {puts $out "$net\t$pip"}}
close $out
set out [open cells.tsv w]; set pins [open pins.tsv w]
foreach cell [get_cells -hierarchical -filter {IS_PRIMITIVE && LOC != ""}] {
    set fields [list $cell [get_property REF_NAME $cell] [get_property BEL $cell] [get_property LOC $cell] [get_tiles -of_objects [get_sites [get_property LOC $cell]]]]
    foreach name [list_property $cell -regexp {^(INIT.*|SRVAL.*|IS_.*_INVERTED|.*REG.*|.*WIDTH.*|WRITE_MODE.*|CARRY_TYPE|MASK|PATTERN|RND|SEL_.*|USE_.*|AUTORESET.*|XORSIMD|.*MULTSEL|SLEEP_ASYNC|CLOCK_DOMAINS|BWE_MODE.*|RST_MODE.*|EN_.*|CASCADE.*|SIM_.*|CE_TYPE.*|PREADDINSEL|[AB]_INPUT|ENADDREN.|RDADDRCHANGE.|SELF_.*|AUTO_SLEEP_LATENCY|BUFGCE_DIVIDE|PRESELECT_I.|STARTUP_SYNC)$}] {lappend fields "$name=[get_property $name $cell]"}
    puts $out [join $fields "\t"]
    if {[string match LUT* [get_property REF_NAME $cell]] || [string match SRL* [get_property REF_NAME $cell]] || [string match RAM*E [get_property REF_NAME $cell]] || [string match RAM*32 [get_property REF_NAME $cell]]} {
        foreach pin [get_pins -of_objects $cell] {puts $pins "$cell\t[get_property REF_PIN_NAME $pin]\t[get_bel_pins -quiet -of_objects $pin]"}
    }
}
close $out; close $pins
# blockpins.tsv: cell, input pin, 0, 1 or open, for every pin of a block or clock buffer that no signal drives
set out [open blockpins.tsv w]
foreach cell [get_cells -hierarchical -quiet -filter {REF_NAME =~ RAMB* || REF_NAME =~ FIFO* || REF_NAME =~ URAM288* || REF_NAME == DSP48E2 || REF_NAME =~ BUFG*}] {
    foreach pin [get_pins -of_objects $cell -filter {DIRECTION == IN}] {
        set type [get_property -quiet TYPE [get_nets -quiet -of_objects $pin]]
        if {$type eq "GROUND"} {puts $out "$cell\t[get_property REF_PIN_NAME $pin]\t0"} elseif {$type eq "POWER"} {puts $out "$cell\t[get_property REF_PIN_NAME $pin]\t1"} elseif {$type eq ""} {puts $out "$cell\t[get_property REF_PIN_NAME $pin]\topen"}
    }
}
close $out
set out [open clockwires.tsv w]
foreach net [get_nets -hierarchical -top_net_of_hierarchical_group -segments] {
    if {![llength [get_pips -quiet -of_objects $net -filter {TILE =~ RCLK* || TILE =~ CMT* || TILE =~ CFG_CONFIG*}]]} continue
    foreach node [get_nodes -quiet -of_objects $net] {
        foreach wire [get_wires -quiet -of_objects $node -filter {TILE_NAME =~ RCLK* || TILE_NAME =~ CMT* || TILE_NAME =~ CFG_CONFIG*}] {puts $out "$net\t$wire\t$node"}
    }
}
close $out
set out [open clockdelays.tsv w]
foreach net [get_nets -hierarchical -top_net_of_hierarchical_group -segments] {
    if {![llength [get_pips -quiet -of_objects $net -filter {TILE =~ RCLK* || TILE =~ CMT*}]]} continue
    foreach {all tile wire delay} [regexp -all -inline {([A-Z]\w*)/(\w+) NoTile/Delay_Arc_Index=(\d+)} [get_property ROUTE $net]] {puts $out "$tile\t$wire\t$delay"}
}
close $out
set out [open sitepips.tsv w]
foreach site [get_sites -filter IS_USED] {puts $out "$site\t[get_site_pips -quiet -of_objects $site -filter IS_USED]"}
close $out
write_bitstream -force -logic_location_file design.bit
