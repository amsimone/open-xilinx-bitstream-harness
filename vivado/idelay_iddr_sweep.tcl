# Change the local delay and capture controls on the routed input probe.
# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 1} {
    error "Expected the routed input-delay checkpoint"
}
if {[version -short] ne "2026.2" ||
        ![regexp {SW Build ([0-9]+)} [version] -> build] || $build ne "6713330"} {
    error "Expected Vivado 2026.2 SW build 6713330"
}
open_checkpoint [lindex $argv 0]
set delay [get_cells -hierarchical -filter {REF_NAME == IDELAYE2}]
set capture [get_cells -hierarchical -filter {REF_NAME == IDDR}]
if {[get_property PART [current_design]] ne [xc7_part] ||
        [llength $delay] != 1 || [llength $capture] != 1 ||
        [get_property LOC $delay] ne "IDELAY_X0Y11" ||
        [get_property LOC $capture] ne "ILOGIC_X0Y11"} {
    error "Expected the V17 IDELAY and IDDR site pair"
}
set nets [get_nets -hierarchical]
set routes [get_property ROUTE $nets]
set sites [list [get_property LOC $delay] [get_property LOC $capture]]
report_route_status -file route-status.rpt
set report [open settings.tsv w]
puts $report "case\ttap\tperformance\tdelay_inverted\tddr_edge\tdelay_site\tcapture_site"
foreach {name taps performance inverted edge} {
    baseline 0 FALSE 0 SAME_EDGE
    tap1 1 FALSE 0 SAME_EDGE
    tap2 2 FALSE 0 SAME_EDGE
    tap4 4 FALSE 0 SAME_EDGE
    tap8 8 FALSE 0 SAME_EDGE
    tap16 16 FALSE 0 SAME_EDGE
    fast_delay 0 TRUE 0 SAME_EDGE
    invert_delay 0 FALSE 1 SAME_EDGE
    opposite 0 FALSE 0 OPPOSITE_EDGE
    pipelined 0 FALSE 0 SAME_EDGE_PIPELINED
    held_out 21 TRUE 0 OPPOSITE_EDGE
} {
    set_property -dict [list IDELAY_VALUE $taps HIGH_PERFORMANCE_MODE $performance \
        IS_IDATAIN_INVERTED "1'b$inverted"] $delay
    set_property DDR_CLK_EDGE $edge $capture
    if {[get_property IDELAY_VALUE $delay] != $taps ||
            [get_property HIGH_PERFORMANCE_MODE $delay] ne $performance ||
            [get_property IS_IDATAIN_INVERTED $delay] ne "1'b$inverted" ||
            [get_property DDR_CLK_EDGE $capture] ne $edge ||
            [list [get_property LOC $delay] [get_property LOC $capture]] ne $sites ||
            [get_property ROUTE $nets] ne $routes} {
        error "Placement, routing or properties changed unexpectedly in $name"
    }
    puts $report "$name\t$taps\t$performance\t$inverted\t$edge\t[join $sites "\t"]"
    flush $report
    write_bitstream "$name.bit"
}
close $report
