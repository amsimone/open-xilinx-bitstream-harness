# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 1 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado and the Basys 3 baseline directory"
}
set baseline [lindex $argv 0]
file copy -force [info script] driver.tcl
open_checkpoint [file join $baseline baseline.dcp]
if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
set nets [get_nets -hierarchical]
set layout [get_cells -hierarchical -filter {IS_PRIMITIVE}]
set placement [list [get_property LOC $layout] [get_property BEL $layout]]
proc routed_nodes {route} {
    set wires {}
    foreach token [regexp -all -inline {[^{}\s]+/[^{}\s]+} $route] {
        lappend wires [regsub {^<[0-9]+>} $token {}]
    }
    if {![llength $wires]} {return {}}
    return [lsort -unique [get_nodes -quiet $wires]]
}
set original_routes {}
set route_nodes {}
foreach net $nets route [get_property ROUTE $nets] {
    dict set original_routes $net $route
    dict set route_nodes $net [routed_nodes $route]
}
proc snapshot {nets file} {
    set out [open $file w]
    foreach pip [lsort -unique [get_pips -of_objects $nets]] {puts $out $pip}
    close $out
}
proc clear_route {net} {
    reset_property IS_ROUTE_FIXED $net
    reset_property FIXED_ROUTE $net
    route_design -quiet -unroute -nets $net
}
proc fix_route {net path} {
    set_property FIXED_ROUTE $path $net
    set_property IS_ROUTE_FIXED TRUE $net
}
snapshot $nets baseline-pips.txt
set planned [open [file join $baseline intended.tsv] r]
gets $planned
set switches {}
while {[gets $planned line] >= 0} {
    lassign [split $line \t] net pip
    dict set switches $net $pip
}
close $planned
set targets [open [file join $baseline targets.tsv] r]
gets $targets
set selections [open selected.tsv w]
fconfigure $selections -buffering line
puts $selections "case\tnet\tmux\tbaseline_pip\tselected_pip"
set attempts [open attempts.tsv w]
fconfigure $attempts -buffering line
puts $attempts "case\tnet\tmux\tresult"
set changed {}
while {[gets $targets line] >= 0} {
    lassign [split $line \t] name mux first last driver sink side row original
    set net [get_nets -hierarchical -filter [format {NAME == "%s"} $name]]
    set wanted [dict get $switches $name]
    if {[llength $net] != 1 || $original ni [get_pips -of_objects $net]} {
        error "Missing original source switch for $name"
    }
    lassign [split $wanted /] tile local
    if {![regexp {^[^.]+\.([^>]+)->>([^>]+)$} $local -> source destination]} {
        error "Invalid outgoing switch $wanted"
    }
    set from [get_nodes -of_objects [get_wires "$tile/$source"]]
    set next [get_nodes -of_objects [get_wires "$tile/$destination"]]
    set end [get_nodes $last]
    set prefix {}
    foreach wire [lindex [dict get $original_routes $net] 0] {
        set node [get_nodes -quiet -of_objects [get_wires -quiet [regsub {^<[0-9]+>} $wire {}]]]
        if {[llength $node] != 1} {break}
        if {$node ne [lindex $prefix end]} {lappend prefix $node}
        if {$node eq $from} {break}
    }
    if {[llength $from] != 1 || [lindex $prefix end] ne $from || [llength $next] != 1 || [llength $end] != 1} {
        puts $attempts [join [list round-01 $name $mux no-alternate] \t]
        puts "No usable source prefix for $wanted, from=$from next=$next end=$end prefix=$prefix"
        continue
    }
    set blocked {}
    foreach owner [lsearch -all -inline -not -exact $nets $net] {
        lappend blocked {*}[dict get $route_nodes $owner]
    }
    set blocked [lsort -unique $blocked]
    if {$next in $blocked} {
        puts $attempts [join [list round-01 $name $mux no-alternate] \t]
        puts "Outgoing switch $wanted enters a node already used by another net"
        continue
    }
    clear_route $net
    set path [find_routing_path -quiet -from $next -to $end -max_nodes 30 -exclude_nodes [lsort -unique [concat $blocked $prefix]]]
    set confined 1
    foreach node $path {
        if {$node in $blocked} {set confined 0; break}
    }
    set seen {}
    if {$confined && [lindex $path 0] eq $next && [lindex $path end] eq $end &&
            ![catch {fix_route $net [concat $prefix $path]}]} {
        set seen [get_pips -of_objects $net]
    }
    if {$wanted in $seen && $original ni $seen} {
        dict set changed $net $wanted
        dict set route_nodes $net [routed_nodes [get_property ROUTE $net]]
        puts $selections [join [list round-01 $name $mux $original $wanted] \t]
        puts $attempts [join [list round-01 $name $mux selected] \t]
    } else {
        clear_route $net
        fix_route $net [lindex [dict get $original_routes $net] 0]
        puts $attempts [join [list round-01 $name $mux no-alternate] \t]
    }
}
close $targets
close $selections
close $attempts
if {[dict size $changed] == 0} {error "No selected outgoing switches"}
foreach net $nets route [get_property ROUTE $nets] {
    if {![dict exists $changed $net] && $route ne [dict get $original_routes $net]} {
        error "An untargeted net changed at $net"
    }
}
if {$placement ne [list [get_property LOC $layout] [get_property BEL $layout]]} {
    error "Placement changed during the directed route variants"
}
dict for {net pip} $changed {
    if {$pip ni [get_pips -of_objects $net]} {error "A required switch was displaced on $net"}
}
report_route_status -file round-01-route.rpt
set report [open round-01-route.rpt]
set status [read $report]
close $report
if {![regexp {# of nets with routing errors[. ]*:\s*0(\s|$)} $status]} {error "Vivado found routing errors"}
snapshot $nets round-01-pips.txt
write_checkpoint round-01.dcp
puts "Verified routed checkpoint with [dict size $changed] directed outgoing switches"
