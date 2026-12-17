# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 3 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, routed PHASER reference, region, and image mode"
}
lassign $argv checkpoint region emit
if {$region ni {0 1} || $emit ni {0 1}} {error "Unexpected region or image mode"}
set lower_tile CMT_TOP_L_LOWER_T_X106Y[expr {18 + 52*$region}]
set upper_tile CMT_TOP_L_UPPER_B_X106Y[expr {31 + 52*$region}]
set cases [open cases.txt w]
set config [open channels.tsv w]
puts $config "case\tnet\told_channel\tnew_channel"
set index 0
foreach {name original} {frequency_ref 0 memory_ref 3} {
    foreach channel [list $original 1 2] {
        open_checkpoint $checkpoint
        if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected device"}
        set net [get_nets $name]
        set others [get_nets -hierarchical -filter [format {NAME != "%s"} $name]]
        set routes [get_property ROUTE $others]
        set cells [get_cells -hierarchical]
        set placement [list [get_property LOC $cells] [get_property BEL $cells]]
        set baseline [lsort -dictionary -unique [get_pips -of_objects $net]]
        set route [list {*}[lindex [get_property ROUTE $net] 0]]
        if {$channel != $original} {
            foreach before [list $lower_tile/MMCMOUT_CLK_FREQ_BB_REBUFOUT$original \
                $lower_tile/MMCM_CLK_FREQBB_REBUFOUT$original $upper_tile/CMT_FREQ_BB_PREF_IN$original] \
                after [list $lower_tile/MMCMOUT_CLK_FREQ_BB_REBUFOUT$channel \
                $lower_tile/MMCM_CLK_FREQBB_REBUFOUT$channel $upper_tile/CMT_FREQ_BB_PREF_IN$channel] {
                set old_node [get_nodes -of_objects [get_wires $before]]
                set new_node [get_nodes -of_objects [get_wires $after]]
                set offset [lsearch -exact $route $old_node]
                if {$offset < 1 || [llength $new_node] != 1} {error "Missing trunk node $before or $after in $route"}
                set route [lreplace $route $offset $offset $new_node]
            }
            reset_property IS_ROUTE_FIXED $net
            reset_property FIXED_ROUTE $net
            route_design -unroute -nets $net
            set_property FIXED_ROUTE $route $net
            set_property IS_ROUTE_FIXED TRUE $net
            route_design -nets $net
        }
        if {[get_property ROUTE $others] ne $routes || [list [get_property LOC $cells] [get_property BEL $cells]] ne $placement ||
            [list {*}[lindex [get_property ROUTE $net] 0]] ne $route} {error "The routed design did not preserve the controls for $name/$channel"}
        set label [format "round-%02d" [incr index]]
        set out [open "$label-before-pips.txt" w]
        foreach pip $baseline {puts $out $pip}
        close $out
        set out [open "$label-pips.txt" w]
        foreach pip [lsort -dictionary -unique [get_pips -of_objects $net]] {puts $out $pip}
        close $out
        report_route_status -file "$label-route.rpt"
        if {$emit} {write_bitstream "$label.bit"} else {write_checkpoint "$label.dcp"}
        puts $cases $label
        puts $config "$label\t$name\t$original\t$channel"
        flush $cases
        flush $config
        close_design
    }
}
close $cases
close $config
