# Change the upstream PIP of one mux while preserving the rest of the design.
# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 4} {
    error "Expected a replay checkpoint, exact target net, mux wire and case count"
}
if {[version -short] ne "2026.2" ||
        ![regexp {SW Build ([0-9]+)} [version] -> build] || $build ne "6713330"} {
    error "Expected Vivado 2026.2 SW build 6713330"
}
lassign $argv checkpoint net_name mux_wire limit
if {![string is integer -strict $limit] || $limit < 1} {
    error "The number of routing cases must be positive"
}
open_checkpoint $checkpoint
set design [current_design]
if {[get_property PART $design] ne [xc7_part]} {
    error "Expected a [xc7_part] checkpoint"
}
set nets [get_nets -hierarchical]
set position [lsearch -exact $nets $net_name]
if {$position < 0} {
    error "Cannot find the exact target net $net_name"
}
set net [lindex $nets $position]
set segments [get_nets -segments -of_objects [get_pins -of_objects $net]]
set other_nets {}
foreach item $nets {
    if {$item ni $segments && $item ne $net} {
        lappend other_nets $item
    }
}
puts "Target net segments: $segments"
set other_routes [get_property ROUTE $other_nets]
set cells [get_cells -hierarchical -filter {IS_PRIMITIVE}]
set layout [list [get_property LOC $cells] [get_property BEL $cells]]

set route [lindex [get_property ROUTE $net] 0]
set source [get_nodes [lindex $route 0]]
set sink [get_nodes [lindex $route end]]
set mux [get_nodes -of_objects [get_wires $mux_wire]]
set tile_name [file dirname $mux_wire]
set destination [file tail $mux_wire]
if {[llength $source] != 1 || [llength $sink] != 1 || [llength $mux] != 1 ||
        [llength $route] < 4 || [get_nodes [lindex $route end-1]] ne $mux ||
        ![regexp {^(INT_L|INT_R)_X[0-9]+Y[0-9]+$} $tile_name]} {
    error "Expected a single routed fabric sink reached through the nominated INT mux"
}

proc save_pips {filename net} {
    set fp [open $filename w]
    foreach pip [lsort [get_pips -of_objects $net]] {
        puts $fp $pip
    }
    close $fp
}
proc clear_target {net} {
    reset_property IS_ROUTE_FIXED $net
    reset_property FIXED_ROUTE $net
    route_design -unroute -nets $net
}

set original [get_pips -of_objects $net]
save_pips baseline-pips.txt $net
report_route_status -file baseline-route.rpt
write_bitstream baseline.bit

set candidates {}
foreach pip [lsort [get_pips -of_objects [get_tiles $tile_name]]] {
    if {$pip in $original ||
            ![regexp {/[^.]+\.([^<]+)->>?([^>]+)$} $pip -> input output] ||
            $output ne $destination} {
        continue
    }
    set predecessor [get_nodes -quiet -of_objects [get_wires -quiet "$tile_name/$input"]]
    if {[llength $predecessor] == 1 && $predecessor ni [list $mux $sink]} {
        lappend candidates [list $pip $predecessor]
    }
}
set cases [open cases.tsv w]
puts $cases "case\tnet\tmux_wire\tselected_pip"
set index 0
foreach candidate $candidates {
    lassign $candidate pip predecessor
    clear_target $net
    if {$source eq $predecessor} {
        set prefix [list $source]
    } else {
        set prefix [find_routing_path -quiet -from $source -to $predecessor \
            -max_nodes 16 -exclude_nodes [list $mux $sink]]
        if {[lindex $prefix 0] ne $source || [lindex $prefix end] ne $predecessor} {
            continue
        }
    }
    set_property FIXED_ROUTE [concat $prefix [list $mux $sink]] $net
    set_property IS_ROUTE_FIXED TRUE $net
    if {$pip ni [get_pips -of_objects $net]} {
        route_design -nets $net
    }
    if {[get_property ROUTE $other_nets] ne $other_routes} {
        foreach other $other_nets before $other_routes after [get_property ROUTE $other_nets] {
            if {$before ne $after} {
                puts "Unrelated net $other before=$before after=$after"
            }
        }
        error "Routing changed on a non-target net"
    }
    if {[list [get_property LOC $cells] [get_property BEL $cells]] ne $layout} {
        error "The fixed design placement changed for $pip"
    }
    set selected [get_pips -of_objects $net]
    if {$pip ni $selected} {
        puts "Rejected $pip because the implemented route uses $selected"
        continue
    }
    incr index
    set name [format "route_%02d" $index]
    puts $cases "$name\t$net_name\t$mux_wire\t$pip"
    flush $cases
    save_pips "$name-pips.txt" $net
    report_route_status -file "$name-route.rpt"
    write_bitstream "$name.bit"
    if {$index == $limit} {
        break
    }
}
close $cases
if {$index != $limit} {
    error "Found $index legal alternate routes for the requested $limit cases"
}
