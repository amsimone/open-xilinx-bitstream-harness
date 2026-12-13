if {$argc != 1 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado and the Basys 3 replay checkpoint"
}
open_checkpoint [lindex $argv 0]
if {[get_property PART [current_design]] ne "xc7a35tcpg236-1"} {error "Unexpected Basys 3 part"}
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
    foreach {check delay} {setup max hold min} {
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
write_sdf -mode sta -process_corner slow slow.sdf
write_sdf -mode sta -process_corner fast fast.sdf
