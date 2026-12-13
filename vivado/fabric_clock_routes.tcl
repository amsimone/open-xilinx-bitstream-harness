if {$argc ni {1 2} || ($argc == 2 && [lindex $argv 1] ne "reset") ||
        [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, a routed Basys 3 fabric baseline and optional reset mode"
}
set baseline [lindex $argv 0]
set sink_pin [expr {$argc == 2 ? "R" : "C"}]
open_checkpoint [file join $baseline baseline.dcp]
if {[get_property PART [current_design]] ne "xc7a35tcpg236-1"} {error "Unexpected part"}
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
    regexp {INT_([LR])_X[0-9]+Y([0-9]+)} $tile -> side y
    set net [get_nets -of_objects [get_pins $driver/O]]
    if {$net ne $logical || $net ne [get_nets -of_objects [get_pins $sink/$sink_pin]]} {
        error "Unexpected endpoint for $logical"
    }
    set wanted "$tile/INT_$side.$source->>$mux"
    set original [lsearch -all -inline [get_pips -of_objects $net] "$tile/INT_$side.*->>$mux"]
    if {[llength $original] != 1} {error "The baseline $net does not exercise $tile/$mux"}
    set original [lindex $original 0]
    set path [lindex [dict get $original_routes $net] 0]
    set lut_output [lsearch -glob $path */*LOGIC_OUTS*]
    set clock_switch [lsearch -exact $path "$tile/$mux"]
    if {$lut_output < 0 || $clock_switch <= $lut_output} {error "Unexpected clock route $path"}
    set nodes [route_nodes $path]
    set begin [lindex $nodes $lut_output]
    set prefix [lrange $nodes 0 $lut_output-1]
    set suffix [lrange $nodes $clock_switch end]
    set end [lindex [route_nodes [list $tile/$source]] 0]
    puts $targets [join [list $net "$tile/$mux" $begin [lindex $suffix end] $driver $sink \
        $side [expr {$y / 50}] $original] \t]
    if {$wanted eq $original || ![dict exists $candidates $logical]} {
        if {$wanted eq $original} {puts "The baseline already uses $wanted on $net"}
        puts $attempts [join [list round-01 $net "$tile/$mux" no-alternate] \t]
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
            if {$wanted in $pips && $original ni $pips && [get_property ROUTE_STATUS $net] eq "ROUTED"} {
                set_property IS_ROUTE_FIXED TRUE $net
                dict set changed $net $wanted
                puts $selected [join [list round-01 $net "$tile/$mux" $original $wanted] \t]
                break
            }
        }
        clear_route $net
        set_property FIXED_ROUTE $path $net
    }
    set result [expr {[dict exists $changed $net] ? "selected" : "no-alternate"}]
    puts $attempts [join [list round-01 $net "$tile/$mux" $result] \t]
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
dict for {net pip} $changed {
    if {$pip ni [get_pips -of_objects $net]} {error "A selected switch was displaced: $pip"}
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
