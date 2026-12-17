# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 2 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, original routed PHASER checkpoint, and region"
}
lassign $argv checkpoint region
if {$region ni {0 1}} {error "Unexpected PHASER clock region"}
set lower_tile CMT_TOP_L_LOWER_T_X106Y[expr {18 + 52*$region}]
set upper_tile CMT_TOP_L_UPPER_B_X106Y[expr {31 + 52*$region}]

proc assign_channel {net route original channel lower_tile upper_tile} {
    if {$original == $channel} {return $route}
    foreach before [list $lower_tile/MMCMOUT_CLK_FREQ_BB_REBUFOUT$original \
        $lower_tile/MMCM_CLK_FREQBB_REBUFOUT$original $upper_tile/CMT_FREQ_BB_PREF_IN$original] \
        after [list $lower_tile/MMCMOUT_CLK_FREQ_BB_REBUFOUT$channel \
        $lower_tile/MMCM_CLK_FREQBB_REBUFOUT$channel $upper_tile/CMT_FREQ_BB_PREF_IN$channel] {
        set old_node [get_nodes -of_objects [get_wires $before]]
        set new_node [get_nodes -of_objects [get_wires $after]]
        set offset [lsearch -exact $route $old_node]
        if {$offset < 1 || [llength $new_node] != 1} {error "Missing trunk node $before or $after on $net"}
        set route [lreplace $route $offset $offset $new_node]
    }
    return $route
}

set table [open profiles.tsv w]
puts $table "case\tfrequency\tmemory"
set requested [open controls.tsv r]
while {[gets $requested record] != -1} {
    lassign [split $record \t] profile frequency memory
    if {![regexp {^[a-z0-9_]+$} $profile] || $frequency ni {0 1 2 3} || $memory ni {0 1 2 3} ||
        $frequency == $memory} {error "Unexpected PHASER rebuffer profile"}
    open_checkpoint $checkpoint
    if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected device"}
    set targets [list [get_nets frequency_ref] [get_nets memory_ref]]
    set others [get_nets -hierarchical -filter {NAME != frequency_ref && NAME != memory_ref}]
    set routes [get_property ROUTE $others]
    set cells [get_cells -hierarchical]
    set placement [list [get_property LOC $cells] [get_property BEL $cells]]
    foreach net $targets old {0 3} new [list $frequency $memory] {
        set baseline [list {*}[lindex [get_property ROUTE $net] 0]]
        dict set planned $net [assign_channel $net $baseline $old $new $lower_tile $upper_tile]
        dict set before $net [get_pips -of_objects $net]
    }
    foreach net $targets {
        reset_property IS_ROUTE_FIXED $net
        reset_property FIXED_ROUTE $net
    }
    route_design -unroute -nets $targets
    foreach net $targets {
        set_property FIXED_ROUTE [dict get $planned $net] $net
        set_property IS_ROUTE_FIXED TRUE $net
    }
    route_design -nets $targets
    if {[get_property ROUTE $others] ne $routes ||
        [list [get_property LOC $cells] [get_property BEL $cells]] ne $placement} {error "Unrelated routing or placement changed"}
    foreach net $targets {
        if {[list {*}[lindex [get_property ROUTE $net] 0]] ne [dict get $planned $net]} {
            error "Unexpected final route for $net at $profile"
        }
        foreach suffix {before after} values [list [dict get $before $net] [get_pips -of_objects $net]] {
            set output [open "${profile}-${net}-${suffix}.txt" w]
            foreach pip [lsort -unique $values] {puts $output $pip}
            close $output
        }
    }
    report_route_status -file "$profile-route.rpt"
    write_bitstream "$profile.bit"
    puts $table "$profile\t$frequency\t$memory"
    flush $table
    close_design
}
close $requested
close $table
