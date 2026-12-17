# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc ni {1 3} || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, the Basys 3 replay checkpoint, and optional setup period or hold uncertainty in ps"
}
open_checkpoint [lindex $argv 0]
if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected Basys 3 part"}
set checks {setup max hold min}
if {$argc == 3} {
    lassign $argv checkpoint check value
    if {$check ni {setup hold} || ![string is integer -strict $value] || $value <= 0} {
        error "Expected setup or hold with a positive integer constraint in ps"
    }
    set ns [expr {$value / 1000.0}]
    if {$check eq "setup"} {
        create_clock -name clk -period $ns -waveform [list 0.0 [expr {$ns / 2.0}]] [get_ports clk]
        set clocks [get_clocks -of_objects [get_ports clk]]
        if {[llength $clocks] != 1 || abs([get_property PERIOD $clocks] - $ns) > 0.000001} {
            error "The timing fixture requires a single $ns ns clock"
        }
        set checks {setup max}
    } else {
        set_clock_uncertainty -hold $ns [get_clocks clk]
        set checks {hold min}
    }
}
file mkdir reports
set input [open paths-request.tsv r]
gets $input
set result [open paths.tsv w]
puts $result "case\tcheck\tcorner\tstartpoint\tendpoint\tdatapath_ns\tslack_ns\trequirement_ns"
set routes [open connections.tsv w]
puts $routes "case\tconnection\tpip"

proc capture_route {stream case connection driver sink} {
    if {[llength $driver] != 1 || [llength $sink] != 1} {
        error "Missing endpoint in $case/$connection: $driver $sink"
    }
    set net [lsort [get_nets -segments -of_objects $driver]]
    if {[llength $net] == 0 || $net ne [lsort [get_nets -segments -of_objects $sink]]} {
        error "Connection changed in $case/$connection"
    }
    set pips [lsort -unique [get_pips -quiet -of_objects $net]]
    if {![llength $pips]} {set pips [list {}]}
    foreach pip $pips {puts $stream [join [list $case $connection $pip] \t]}
}

while {[gets $input line] >= 0} {
    lassign [split $line \t] case launch lut capture port native_launch native_lut native_port native_capture
    if {![regexp {^path_[0-9]{3}$} $case]} {error "Invalid timing path label $case"}
    set start [get_pins $native_launch/C]
    set through [get_pins $native_lut/$native_port]
    set end [get_pins $native_capture/D]
    capture_route $routes $case data [get_pins $native_launch/Q] $through
    capture_route $routes $case local [get_pins $native_lut/O] $end
    foreach {check delay} $checks {
        set options [list -from $start -to $end -through $through -max_paths 1 -delay_type $delay -no_report_unconstrained]
        set path [get_timing_paths {*}$options]
        if {[llength $path] != 1} {error "Expected a unique $check path for $case"}
        set row [list $case $check]
        foreach key {CORNER STARTPOINT_PIN ENDPOINT_PIN DATAPATH_DELAY SLACK REQUIREMENT} {
            lappend row [get_property $key $path]
        }
        puts $result [join $row \t]
        report_timing {*}$options -path_type full_clock_expanded -input_pins -file "reports/${case}-${check}.rpt"
    }
    flush $result
}
close $input
close $result
close $routes
report_route_status -file route-status.rpt
if {$argc == 1} {
    write_sdf -mode sta -process_corner slow slow.sdf
    write_sdf -mode sta -process_corner fast fast.sdf
}
