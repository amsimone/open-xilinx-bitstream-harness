# All four PHASER_IN sites of one clock region of the Basys 3 part, each with its clock on a regional buffer: <region 0|1>.
# round-base.bit is the reference. Every other bitstream differs from it in one setting, changed at all four sites on the same
# placement and routes, or has one regional buffer disconnected from its PHASER, which takes the route of that clock away.
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Unexpected Vivado"}
set region [lindex $argv 0]
if {$region ni {0 1}} {error "Unexpected clock region $region"}
read_verilog probe.v
synth_design -top phaser_site_probe -part xc7a35tcpg236-1 -flatten_hierarchy none
create_clock -period 10 [get_ports clk]
foreach {port pin} {clk W5 switch0 V17 switch1 V16} {set_property -dict "PACKAGE_PIN $pin IOSTANDARD LVCMOS33" [get_ports $port]}
foreach {port pin} {led[0] U16 led[1] E19 led[2] U19 led[3] V19} {set_property -dict "PACKAGE_PIN $pin IOSTANDARD LVCMOS33" [get_ports $port]}
if {$region} {set_property CLOCK_DEDICATED_ROUTE BACKBONE [get_nets osc]}
opt_design; place_design; route_design
report_route_status -file route.rpt
set out [open pips.tsv w]
foreach net [get_nets -hierarchical -top_net_of_hierarchical_group -segments] {foreach pip [get_pips -quiet -of_objects $net] {puts $out "$net\t$pip"}}
close $out
set out [open sites.tsv w]
foreach cell [get_cells -filter {REF_NAME == PHASER_IN_PHY || REF_NAME == BUFR}] {puts $out "$cell\t[get_property REF_NAME $cell]\t[get_property LOC $cell]"}
close $out
write_checkpoint -force routed.dcp
set_property SEVERITY {Warning} [get_drc_checks]
write_bitstream -force round-base.bit
set phasers [get_cells -filter {REF_NAME == PHASER_IN_PHY}]
set log [open settings.tsv w]
foreach {case name value} {source OUTPUT_CLK_SRC MEM_REF divide CLKOUT_DIV 2 recal DQS_AUTO_RECAL 1'b0 pattern DQS_FIND_PATTERN 3'b000 offset SEL_CLK_OFFSET 1} {
    set former [get_property $name [lindex $phasers 0]]
    foreach cell $phasers {if {[get_property $name $cell] ne $former} {error "The sites differ in $name"}}
    set_property $name $value $phasers
    puts $log "$case\t$name\t$former\t[get_property $name [lindex $phasers 0]]"
    write_bitstream -force round-$case.bit
    set_property $name $former $phasers
}
close $log
# The reference once more: nothing may be left of the changes.
write_bitstream -force round-again.bit
close_design
for {set n 0} {$n < 4} {incr n} {
    open_checkpoint routed.dcp
    set_property SEVERITY {Warning} [get_drc_checks]
    set net [get_nets line[$n]]
    set others [get_nets -hierarchical -filter "NAME != line\[$n\]"]
    set routes [get_property ROUTE $others]
    route_design -unroute -nets $net
    set_property DONT_TOUCH false [get_cells buffer$n]
    disconnect_net -net $net -objects [get_pins buffer$n/I]
    if {[get_property ROUTE $others] ne $routes} {error "Another route changed with line $n"}
    write_bitstream -force round-line$n.bit
    close_design
}
