# Move the phaser reference clocks of a routed phy design (generate_hard_block_probes.py) to chosen clock lines: <checkpoint>.
# Every CMT clock region has four lines, and its nets freq_*, mem_* and sync_* get three different ones that depend on the
# case (0 to 7) and region, so the cases together use every line for every net. Case n is written to the folder case-n.
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
open_checkpoint [lindex $argv 0]
set brace [format %c 123]
foreach freq [lsort [get_nets -hierarchical -regexp {freq_[0-9]+_[0-9]+}]] {
    set region [string range $freq 5 end]
    foreach kind {freq mem sync} mux {0 1 2} {
        set route [get_property ROUTE [get_nets ${kind}_$region]]
        if {![regexp {^\W*(\S+)\s+(\S+).*?(CMT_TOP_[LR])_UPPER_B_X(\d+)Y(\d+)/CMT_FREQ_PHASER_REFMUX_\d(.*)$} $route - first second side x y rest]} {error "No reference multiplexer in $route"}
        set parts(${kind}_$region) [list $first $second $side $x $y $rest $mux]
    }
    lappend regions $region
}
for {set case 0} {$case < 8} {incr case} {
    set step [expr {$case < 4 ? 1 : 3}]
    set routes {}
    foreach region $regions {
        set index [lsearch $regions $region]
        foreach kind {freq mem sync} {
            lassign $parts(${kind}_$region) first second side x y rest mux
            set line [expr {($index + $case + $step * $mux) % 4}]
            set upper ${side}_UPPER_B_X${x}Y$y
            set buffer [expr {[string match *MMCM* $first] ? "${side}_LOWER_T_X${x}Y[expr {$y - 13}]/MMCMOUT" : "$upper/PLLOUT"}]_CLK_FREQ_BB_REBUFOUT$line
            lappend routes ${kind}_$region " $brace $first $second $buffer ${side}_UPPER_T_X${x}Y[expr {$y + 13}]/PLL_CLK_FREQ_BB${line}_NS $upper/CMT_FREQ_BB_PREF_IN$line $upper/CMT_FREQ_PHASER_REFMUX_$mux$rest"
        }
    }
    set nets [get_nets [dict keys $routes]]
    set_property IS_ROUTE_FIXED 0 $nets
    route_design -unroute -nets $nets
    foreach {net route} $routes {set_property FIXED_ROUTE $route [get_nets $net]}
    file mkdir case-$case
    report_route_status -file case-$case/reference-route.rpt
    set out [open case-$case/reference-pips.tsv w]
    foreach net $nets {foreach pip [lsort [get_pips -quiet -of_objects $net]] {puts $out "$net\t$pip"}}
    close $out
    write_bitstream -force case-$case/reference.bit
}
