if {$argc ni {3 4} || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, a baseline checkpoint, target table, and round count"
}
lassign $argv checkpoint targets rounds previous
if {![string is integer -strict $rounds] || $rounds < 1} {error "Invalid IMUX round count"}
file copy -force [info script] driver.tcl

proc snapshot_pips {nets path} {
    set out [open $path w]
    foreach pip [lsort -unique [get_pips -of_objects $nets]] {puts $out $pip}
    close $out
}

proc reset_net {net} {
    reset_property IS_ROUTE_FIXED $net
    reset_property FIXED_ROUTE $net
    route_design -quiet -unroute -nets $net
}

proc bind_route {net path} {
    set_property FIXED_ROUTE $path $net
    set_property IS_ROUTE_FIXED TRUE $net
}

proc route_nodes {route} {
    return [lsort -unique [regexp -all -inline {[^{}\s]+/[^{}\s]+} $route]]
}

proc selected_options {tile mux sink current} {
    set options {}
    foreach pip [lsort [get_pips -of_objects [get_tiles $tile]]] {
        if {$pip eq $current || ![regexp {/[^.]+\.([^<]+)->>?([^>]+)$} $pip -> input output] ||
                $output ne [file tail $mux]} {continue}
        set from [get_nodes -quiet -of_objects [get_wires -quiet "$tile/$input"]]
        if {[llength $from] == 1 && $from ni [list $mux $sink]} {lappend options [list $pip $from]}
    }
    return $options
}

set source [open $targets r]
if {[gets $source] ne "net\tmux\tsource_node\tsink_node\tsource\tsink\torientation\trow\tmux_pip"} {
    error "Unexpected routed IMUX target table"
}
set plan {}
while {[gets $source line] >= 0} {lappend plan [split $line "\t"]}
close $source
set results [open selected.tsv w]
puts $results "case\tnet\tmux\tbaseline_pip\tselected_pip"
set attempts [open attempts.tsv w]
puts $attempts "case\tnet\tmux\tresult"
set used {}
set first 1
if {$previous ne {}} {
    set input [open $previous r]
    if {[gets $input] ne "case\tnet\tmux\tbaseline_pip\tselected_pip"} {error "Unexpected previous selections"}
    while {[gets $input line] >= 0} {
        lassign [split $line "\t"] case net mux baseline selected
        if {![regexp {^round-([0-9]+)$} $case -> index]} {error "Invalid previous IMUX round $case"}
        scan $index %d number
        set first [expr {max($first, $number + 1)}]
        dict set used $net $selected 1
    }
    close $input
}
for {set round $first} {$round < $first + $rounds} {incr round} {
    set label [format "round-%02d" $round]
    open_checkpoint $checkpoint
    if {[get_property PART [current_design]] ne "xc7a35tcpg236-1"} {error "Unexpected part"}
    set nets [get_nets -hierarchical]
    set initial_routes {}
    set owners {}
    foreach net $nets route [get_property ROUTE $nets] {
        dict set initial_routes $net $route
        foreach node [route_nodes $route] {dict set owners $node $net 1}
    }
    set cells [get_cells -hierarchical -filter {IS_PRIMITIVE}]
    set layout [list [get_property LOC $cells] [get_property BEL $cells]]
    if {$round == $first} {snapshot_pips $nets baseline-pips.txt}
    set changed {}
    foreach target $plan {
        lassign $target name wire from to driver receiver side row baseline
        set net [get_nets -hierarchical -filter [format {NAME == "%s"} $name]]
        if {[llength $net] != 1} {error "The baseline target $name is missing"}
        set old [lindex [dict get $initial_routes $net] 0]
        set begin [get_nodes $from]
        set end [get_nodes $to]
        set mux [get_nodes -of_objects [get_wires $wire]]
        if {[llength $begin] != 1 || [llength $end] != 1 || [llength $mux] != 1 ||
                [get_nodes [lindex $old end-1]] ne $mux || $baseline ni [get_pips -of_objects $net]} {
            error "The baseline path does not match the recorded target $name"
        }
        set candidates [selected_options [file dirname $wire] $wire $end $baseline]
        set took {}
        reset_net $net
        foreach candidate $candidates {
            lassign $candidate pip other
            if {[dict exists $used $name $pip]} {continue}
            if {$begin eq $other} {
                set prefix [list $begin]
            } else {
                set prefix [find_routing_path -quiet -from $begin -to $other -max_nodes 16 -exclude_nodes [list $mux $end]]
                if {[lindex $prefix 0] ne $begin || [lindex $prefix end] ne $other} {continue}
            }
            set path [concat $prefix [list $mux $end]]
            set in_use {}
            foreach node $path {
                if {![dict exists $owners $node]} {continue}
                foreach owner [dict keys [dict get $owners $node]] {
                    if {$owner ne $net} {lappend in_use $owner}
                }
            }
            if {[llength $in_use]} {
                puts "IMUX skipped $pip because the path crosses [join $in_use {, }]"
                continue
            }
            if {[catch {bind_route $net $path}]} {
                reset_net $net
                continue
            }
            if {$pip ni [get_pips -of_objects $net]} {
                catch {route_design -quiet -nets $net}
            }
            if {$pip in [get_pips -of_objects $net]} {
                set took $pip
                foreach node [route_nodes $old] {dict unset owners $node $net}
                foreach node $path {dict set owners $node $net 1}
                dict set used $name $pip 1
                dict set changed $net $pip
                puts $results [join [list $label $name $wire $baseline $pip] "\t"]
                break
            }
            reset_net $net
        }
        if {$took eq {}} {
            bind_route $net $old
            if {$baseline ni [get_pips -of_objects $net]} {route_design -quiet -nets $net}
        }
        puts $attempts [join [list $label $name $wire [expr {$took eq {} ? "no-alternate" : "selected"}]] "\t"]
    }
    foreach net $nets actual [get_property ROUTE $nets] {
        if {![dict exists $changed $net] && [dict get $initial_routes $net] ne $actual} {
            error "An untargeted net changed at $net in $label"
        }
    }
    if {$layout ne [list [get_property LOC $cells] [get_property BEL $cells]]} {
        error "The fixed layout changed during $label"
    }
    dict for {net selected} $changed {
        if {$selected ni [get_pips -of_objects $net]} {
            error "The selected PIP was displaced at $net in $label"
        }
    }
    flush $results
    flush $attempts
    if {[dict size $changed]} {
        report_route_status -file "$label-route.rpt"
        set report [open "$label-route.rpt" r]
        set text [read $report]
        close $report
        if {![regexp {# of nets with routing errors[. ]*:\s*0(\s|$)} $text]} {
            error "Vivado found a route resource conflict in $label"
        }
        snapshot_pips $nets "$label-pips.txt"
        write_checkpoint "$label.dcp"
    }
    puts "IMUX $label selected [dict size $changed] of [llength $plan] targets"
    close_design
}
close $attempts
close $results
