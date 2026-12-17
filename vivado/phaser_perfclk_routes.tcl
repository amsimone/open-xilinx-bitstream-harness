# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc ni {1 2} || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Unexpected Vivado"}
lassign $argv checkpoint region
if {$region eq {}} {set region 0}
if {$region ni {0 1}} {error "Unexpected clock region $region"}
set row [expr {26 + 52 * $region}]
set hclk HCLK_CMT_L_X106Y$row
set ioi HCLK_IOI3_X113Y$row
set labels [open cases.txt w]
for {set channel 0} {$channel < 4} {incr channel} {
    open_checkpoint $checkpoint
    if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
    set net [get_nets -of_objects [get_pins phaser/RCLK]]
    if {[llength $net] != 1} {error "Expected the PHASER RCLK driver"}
    set pips [get_pips -of_objects $net]
    set original {}
    foreach pip $pips {
        if {[regexp {\.HCLK_CMT_PHASERIN_RCLK[0-3]->>HCLK_CMT_MUX_PHSR_PERFCLK([0-3])$} $pip -> index]} {lappend original $index}
    }
    if {[llength $original] != 1} {error "Expected exactly one PHASER performance channel, got $pips"}
    set old [lindex $original 0]
    if {$channel == 0} {
        set f [open baseline-pips.txt w]
        foreach pip [lsort -unique $pips] {puts $f $pip}
        close $f
    }
    set others [get_nets -hierarchical -filter [format {NAME != "%s"} $net]]
    set paths [get_property ROUTE $others]
    set cells [get_cells -hierarchical]
    set layout [list [get_property LOC $cells] [get_property BEL $cells]]
    set route [list {*}[lindex [get_property ROUTE $net] 0]]
    if {$channel != $old} {
        foreach a [list $hclk/HCLK_CMT_MUX_PHSR_PERFCLK$old $ioi/HCLK_IOI_IO_PLL_CLK${old}_DMUX $ioi/HCLK_IOI_RCLK$old] \
                b [list $hclk/HCLK_CMT_MUX_PHSR_PERFCLK$channel $ioi/HCLK_IOI_IO_PLL_CLK${channel}_DMUX $ioi/HCLK_IOI_RCLK$channel] {
            set former [get_nodes -of_objects [get_wires $a]]
            set next [get_nodes -of_objects [get_wires $b]]
            set offset [lsearch -exact $route $former]
            if {$offset < 1 || [llength $next] != 1} {error "Missing baseline or new node at $a -> $b in $route"}
            set route [lreplace $route $offset $offset $next]
        }
        reset_property IS_ROUTE_FIXED $net
        reset_property FIXED_ROUTE $net
        route_design -unroute -nets $net
        set_property FIXED_ROUTE $route $net
        set_property IS_ROUTE_FIXED TRUE $net
        route_design -nets $net
    }
    if {[get_property ROUTE $others] ne $paths || [list [get_property LOC $cells] [get_property BEL $cells]] ne $layout ||
            [list {*}[lindex [get_property ROUTE $net] 0]] ne $route} {error "The routed design did not retain the experiment controls in channel $channel"}
    set label [format "round-%02d" [expr {$channel+1}]]
    set f [open "$label-pips.txt" w]
    foreach pip [lsort -unique [get_pips -of_objects $net]] {puts $f $pip}
    close $f
    report_route_status -file "$label-route.rpt"
    write_checkpoint "$label.dcp"
    puts $labels $label
    flush $labels
    close_design
}
close $labels
