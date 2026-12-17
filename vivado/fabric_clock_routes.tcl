# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
set mode [lindex $argv 1]
if {$argc ni {1 2} || $mode ni {{} reset intermediate} ||
        [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, a routed Basys 3 fabric baseline and optional reset or intermediate mode"
}
set baseline [lindex $argv 0]
set sink_pin [expr {$mode eq "reset" ? "R" : "C"}]
open_checkpoint [file join $baseline baseline.dcp]
if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
file copy -force [info script] driver.tcl

proc route_nodes {wires} {
    set result {}
    foreach token $wires {
        set wire [get_wires -quiet [regsub {^<[0-9]+>} $token {}]]
        if {[llength $wire] != 1} {error "Cannot locate route wire $token"}
        set node [get_nodes -of_objects $wire]
        if {[llength $node] != 1} {error "Expected exactly one node for $wire"}
        lappend result $node
    }
    return $result
}

proc snapshot {nets name} {
    set file [open $name w]
    foreach pip [lsort -unique [get_pips -of_objects $nets]] {puts $file $pip}
    close $file
}

proc clear_route {net} {
    reset_property IS_ROUTE_FIXED $net
    reset_property FIXED_ROUTE $net
    route_design -quiet -unroute -nets $net
}

proc distinct_nodes {nodes occupied} {
    set result {}
    foreach node $nodes {
        if {$node eq [lindex $result end]} {continue}
        if {$node in $occupied || $node in $result} {return {}}
        lappend result $node
    }
    return $result
}

proc has_requested_pip {choices pips} {
    foreach pip $choices {
        if {$pip in $pips} {return 1}
    }
    return 0
}

set planned [open prefixes.tsv r]
set candidates {}
while {[gets $planned row] >= 0} {
    lassign [split $row \t] net wires
    dict lappend candidates $net $wires
}
close $planned

set nets [get_nets -hierarchical]
set primitives [get_cells -hierarchical -filter {IS_PRIMITIVE}]
set placement [list [get_property LOC $primitives] [get_property BEL $primitives]]
set original_routes {}
foreach net $nets route [get_property ROUTE $nets] {dict set original_routes $net $route}
snapshot $nets baseline-pips.txt

if {$mode eq "intermediate"} {
    set route_targets [open [file join $baseline intermediate.tsv] r]
    if {[gets $route_targets] ne "net\ttile\tdestination\tsource"} {error "Unexpected intermediate route table"}
    set forced {}
    while {[gets $route_targets row] >= 0} {
        lassign [split $row \t] logical tile destination source
        dict set forced $logical [list $tile $destination $source]
    }
    close $route_targets
}

set choices [open [file join $baseline choices.tsv] r]
if {[gets $choices] ne "net\tdriver\tsink\ttile\tmux\tsource"} {error "Unexpected choices.tsv header"}
set targets [open [file join $baseline targets.tsv] w]
puts $targets "net\tmux\tsource_node\tsink_node\tsource\tsink\torientation\trow\tmux_pip"
set selected [open selected.tsv w]
puts $selected "case\tnet\tmux\tbaseline_pip\tselected_pip"
set attempts [open attempts.tsv w]
puts $attempts "case\tnet\tmux\tresult"
set changed {}
while {[gets $choices row] >= 0} {
    lassign [split $row \t] logical driver sink tile mux source
    set net [get_nets -of_objects [get_pins $driver/O]]
    if {$net ne $logical || $net ne [get_nets -of_objects [get_pins $sink/$sink_pin]]} {
        error "Unexpected endpoint for $logical"
    }
    set initial [get_pips -of_objects $net]
    set target_tile $tile
    set destination $mux
    if {$mode eq "intermediate"} {
        lassign [dict get $forced $logical] target_tile destination source
        set original [lsearch -all -inline $initial "*LOGIC_OUTS*->>*"]
    } else {
        set original [lsearch -all -inline $initial "$tile/INT_*.*->>$mux"]
    }
    if {[llength $original] != 1} {error "Missing the original switch on $net"}
    set original [lindex $original 0]
    regexp {INT_([LR])_X[0-9]+Y([0-9]+)} $target_tile -> side y
    set wanted "$target_tile/INT_$side.$source->>$destination"
    set forms [list $wanted]
    if {$mode eq "intermediate"} {
        lappend forms "$target_tile/INT_$side.$source<<->>$destination" "$target_tile/INT_$side.$destination<<->>$source"
    }
    set switch "$target_tile/$destination"
    set path [lindex [dict get $original_routes $net] 0]
    set lut_output [lsearch -glob $path */*LOGIC_OUTS*]
    set clock_switch [lsearch -exact $path "$tile/$mux"]
    if {$lut_output < 0 || $clock_switch <= $lut_output} {error "Unexpected clock route $path"}
    set nodes [route_nodes $path]
    set begin [lindex $nodes $lut_output]
    set prefix [lrange $nodes 0 $lut_output-1]
    set suffix [lrange $nodes $clock_switch end]
    if {$mode eq "intermediate"} {
        set end [lindex $nodes $clock_switch-1]
    } else {
        set end [lindex [route_nodes [list $tile/$source]] 0]
    }
    puts $targets [join [list $net $switch $begin [lindex $suffix end] $driver $sink \
        $side [expr {$y / 50}] $original] \t]
    if {[has_requested_pip $forms $initial] || ![dict exists $candidates $logical]} {
        puts $attempts [join [list round-01 $net $switch no-alternate] \t]
        continue
    }

    set blocked [concat $prefix $suffix]
    foreach other [lsearch -all -inline -not -exact $nets $net] {
        if {[get_property TYPE $other] in {GROUND POWER}} {continue}
        set wires [regexp -all -inline {[^{}\s]+/[^{}\s]+} [get_property ROUTE $other]]
        lappend blocked {*}[route_nodes $wires]
    }
    set blocked [lsort -unique $blocked]

    foreach candidate [dict get $candidates $logical] {
        if {[catch {route_nodes $candidate} route]} {continue}
        set middle [distinct_nodes $route $blocked]
        if {[lindex $middle 0] ne $begin || [lindex $middle end] ne $end} {continue}
        clear_route $net
        if {![catch {set_property FIXED_ROUTE [concat $prefix $middle $suffix] $net}]} {
            set pips [get_pips -of_objects $net]
            if {[has_requested_pip $forms $pips] && $original ni $pips && [get_property ROUTE_STATUS $net] eq "ROUTED"} {
                set_property IS_ROUTE_FIXED TRUE $net
                dict set changed $net $forms
                puts $selected [join [list round-01 $net $switch $original $wanted] \t]
                break
            }
        }
        clear_route $net
        set_property FIXED_ROUTE $path $net
    }
    set result [expr {[dict exists $changed $net] ? "selected" : "no-alternate"}]
    puts $attempts [join [list round-01 $net $switch $result] \t]
}
close $choices
close $targets
close $selected
close $attempts

if {![dict size $changed]} {error "No forced fabric clock paths were accepted"}
foreach net $nets route [get_property ROUTE $nets] {
    if {![dict exists $changed $net] && [dict get $original_routes $net] ne $route} {
        error "Unrelated route changed: $net"
    }
}
dict for {net forms} $changed {
    if {![has_requested_pip $forms [get_pips -of_objects $net]]} {
        error "A selected switch was displaced: [lindex $forms 0]"
    }
}
if {$placement ne [list [get_property LOC $primitives] [get_property BEL $primitives]]} {
    error "Placement changed"
}
report_route_status -file round-01-route.rpt
set report [open round-01-route.rpt]
set status [read $report]
close $report
if {![regexp {# of nets with routing errors[. ]*:\s*0(\s|$)} $status]} {
    error "The forced fabric clock paths have routing errors"
}
snapshot $nets round-01-pips.txt
write_checkpoint round-01.dcp
