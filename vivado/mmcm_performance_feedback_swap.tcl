# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 1 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected Vivado and a region"}
set region [lindex $argv 0]
if {$region ni {0 1}} {error "Unexpected region"}
set cmt CMT_TOP_L_LOWER_B_X106Y[lindex {9 61} $region]
set y [lindex {26 78} $region]
set hclk HCLK_CMT_L_X106Y$y
set ioi HCLK_IOI3_X113Y$y
foreach case {base 0 1 2 3} {
    open_checkpoint perf-clock.dcp
    if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
    set net [get_nets -of_objects [get_pins clocks/CLKFBOUT]]
    set baseline [lsort [get_pips -of_objects $net]]
    set cells [lsort [get_cells -hierarchical -filter {IS_PRIMITIVE}]]
    set placements [list [get_property LOC $cells] [get_property BEL $cells]]
    set other {}
    foreach candidate [lsort [get_nets -hierarchical]] {
        if {$candidate ne $net} {lappend other $candidate}
    }
    set routes [get_property ROUTE $other]
    if {$case ne "base"} {
        unset -nocomplain old post
        foreach pip $baseline {
            regexp {MMCM_CLKFBOUT->>CMT_L_LOWER_B_CLK_PERF([0-3])$} $pip -> old
            regexp {HCLK_CMT_MUX_PHSR_PERFCLK([0-3])$} $pip -> post
        }
        if {![info exists old] || ![info exists post]} {error "Missing native performance branch"}
        set route [get_property ROUTE $net]
        set before [list $cmt/CMT_L_LOWER_B_CLK_PERF$old $hclk/HCLK_CMT_MUX_PHSR_PERFCLK$post \
                         $ioi/HCLK_IOI_IO_PLL_CLK${post}_DMUX $ioi/HCLK_IOI_RCLK$post]
        set after [list $cmt/CMT_L_LOWER_B_CLK_PERF$case $hclk/HCLK_CMT_MUX_PHSR_PERFCLK$case \
                        $ioi/HCLK_IOI_IO_PLL_CLK${case}_DMUX $ioi/HCLK_IOI_RCLK$case]
        set replacements {}
        foreach previous $before next $after {
            set former [get_nodes -of_objects [get_wires $previous]]
            set selected [get_nodes -of_objects [get_wires $next]]
            if {[llength $former] != 1 || [llength $selected] != 1 || [string first $former $route] < 0} {
                error "The feedback tree is missing $previous: $route"
            }
            lappend replacements $former $selected
        }
        set requested [string map $replacements $route]
        reset_property IS_ROUTE_FIXED $net
        reset_property FIXED_ROUTE $net
        route_design -unroute -nets $net
        set_property FIXED_ROUTE $requested $net
        set_property IS_ROUTE_FIXED TRUE $net
        route_design -nets $net
    }
    if {[get_property ROUTE $other] ne $routes || [list [get_property LOC $cells] [get_property BEL $cells]] ne $placements} {
        error "Placement or unrelated routes changed in case $case"
    }
    set pips [open "$case-pips.tsv" w]
    foreach pip [lsort [get_pips -of_objects $net]] {puts $pips $pip}
    close $pips
    report_route_status -file "$case-route.rpt"
    write_checkpoint "$case.dcp"
    close_design
}
