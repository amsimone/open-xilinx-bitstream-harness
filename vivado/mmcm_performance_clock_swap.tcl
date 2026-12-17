# Change only the selected performance-channel node in each fixed route.
# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc ni {1 2} || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Pinned Vivado and one case expected"}
lassign $argv case region
if {$region eq {}} {set region 0}
if {$region ni {0 1}} {error "Expected region index 0 or 1"}
set profiles [dict create lo {2 3} hi {0 1} combined {0 1 2 3} open {0 2 3} rotated {0 1 2 3} \
                  remaining_a {0 1 2 3} remaining_b {0 1 2 3}]
set cross_channels [dict create open {0 3 1 2} rotated {1 2 3 0} remaining_a {1 0 2 3} remaining_b {0 1 2 3}]
if {$case ne "base" && ![dict exists $profiles $case]} {error "Unknown switch profile"}
open_checkpoint perf-clock.dcp
if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected Basys 3 part"}
set cmt CMT_TOP_L_LOWER_B_X106Y[lindex {9 61} $region]
set hclk HCLK_CMT_L_X106Y[lindex {26 78} $region]
set ioi HCLK_IOI3_X113Y[lindex {26 78} $region]
set old_channels {2 3 0 1}
set hclk_channels {2 3 1 0}
set cells [lsort [get_cells -hierarchical -filter {IS_PRIMITIVE}]]
set layout [list [get_property LOC $cells] [get_property BEL $cells]]
set all_nets [lsort [get_nets -hierarchical]]
set affected {}
set routes {}
set pips [open $case-pips.tsv w]
puts $pips "clock_output\tphysical_pip"
if {$case eq "base"} {set indices {}} else {set indices [dict get $profiles $case]}
for {set index 0} {$index < 4} {incr index} {
    set net [get_nets -of_objects [get_pins clocks/CLKOUT$index]]
    if {[llength $net] != 1} {error "Could not find clocks/CLKOUT$index"}
    if {$index ni $indices} {continue}
    set old [lindex $old_channels $index]
    set post [lindex $hclk_channels $index]
    set route [lindex [get_property ROUTE $net] 0]
    if {[dict exists $cross_channels $case]} {
        set new [lindex [dict get $cross_channels $case] $index]
        set before [list $cmt/CMT_L_LOWER_B_CLK_PERF$old $hclk/HCLK_CMT_MUX_PHSR_PERFCLK$post \
                         $ioi/HCLK_IOI_IO_PLL_CLK${post}_DMUX $ioi/HCLK_IOI_RCLK$post]
        set replacement [list $cmt/CMT_L_LOWER_B_CLK_PERF$new $hclk/HCLK_CMT_MUX_PHSR_PERFCLK$new \
                              $ioi/HCLK_IOI_IO_PLL_CLK${new}_DMUX $ioi/HCLK_IOI_RCLK$new]
    } else {
        set new [expr {$old ^ 1}]
        set before [list $cmt/CMT_L_LOWER_B_CLK_PERF$old]
        set replacement [list $cmt/CMT_L_LOWER_B_CLK_PERF$new]
    }
    foreach previous $before next $replacement {
        set node [get_nodes -of_objects [get_wires $previous]]
        set switch [get_nodes -of_objects [get_wires $next]]
        set offset [lsearch -exact $route $node]
        if {$offset < 1 || [llength $switch] != 1} {error "Expected $previous in the route for CLKOUT$index"}
        set route [lreplace $route $offset $offset $switch]
    }
    dict set routes $net $route
    lappend affected $net
}
set others {}
foreach net $all_nets {if {$net ni $affected} {lappend others $net}}
set stable [get_property ROUTE $others]
if {[llength $affected]} {
    reset_property IS_ROUTE_FIXED $affected
    reset_property FIXED_ROUTE $affected
    route_design -unroute -nets $affected
    dict for {net route} $routes {
        set_property FIXED_ROUTE $route $net
        set_property IS_ROUTE_FIXED TRUE $net
    }
    route_design -nets $affected
}
if {[get_property ROUTE $others] ne $stable || [list [get_property LOC $cells] [get_property BEL $cells]] ne $layout} {
    error "Placement or unrelated routes changed in $case"
}
for {set index 0} {$index < 4} {incr index} {
    set net [get_nets -of_objects [get_pins clocks/CLKOUT$index]]
    set actual [list {*}[lindex [get_property ROUTE $net] 0]]
    if {[dict exists $routes $net] && $actual ne [dict get $routes $net]} {
        error "Performance channel differs for $net, expected [dict get $routes $net], measured $actual"
    }
    foreach pip [lsort [get_pips -of_objects $net]] {puts $pips [join [list $index $pip] \t]}
}
close $pips
report_route_status -file $case-route.rpt
write_checkpoint $case.dcp
