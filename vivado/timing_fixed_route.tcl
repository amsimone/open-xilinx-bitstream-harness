# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 1 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {
    error "Expected the pinned Vivado and the Basys 3 timing replay checkpoint"
}
open_checkpoint [lindex $argv 0]
if {[get_property PART [current_design]] ne [xc7_part]} {
    error "Unexpected replay part"
}

set capture_cell CLBLL_L_X2Y2_SLICE_X0Y2_A_FDRE
set lut CLBLL_L_X2Y2_SLICE_X0Y2_ALUT/LUT6
set sink [get_pins $capture_cell/D]
set lut_out [get_pins $lut/O]
set clock [get_pins CLK_BUFG_BOT_R_X60Y48_BUFGCTRL_X0Y0_BUFGCTRL/O]
set summary [open paths.tsv w]
puts $summary "path\tcheck\tcorner\tstartpoint\tendpoint\tdatapath_ns\tslack_ns"
set routes [open route-pips.tsv w]
puts $routes "connection\tdriver\tsink\tpip"

proc record_connection {file label driver sink} {
    if {[llength $driver] != 1 || [llength $sink] != 1} {
        error "Expected one driver and sink for $label"
    }
    set nets [lsort [get_nets -segments -of_objects $driver]]
    set sink_nets [lsort [get_nets -segments -of_objects $sink]]
    if {[llength $nets] == 0 || $nets ne $sink_nets} {
        error "The routed connection $label has unexpected endpoints"
    }
    set pips [lsort -unique [get_pips -quiet -of_objects $nets]]
    if {[llength $pips] == 0} {set pips [list {}]}
    foreach pip $pips {
        puts $file [join [list $label $driver $sink $pip] "\t"]
    }
}

record_connection $routes lut_to_capture $lut_out $sink
record_connection $routes clock_to_capture $clock [get_pins $capture_cell/C]
foreach {path launch input} {
    launch0 CLBLL_L_X2Y14_SLICE_X0Y14_C5_FDRE I0
    launch1 CLBLL_L_X2Y2_SLICE_X1Y2_B_FDRE I3
} {
    set source [get_pins $launch/C]
    set lut_in [get_pins $lut/$input]
    record_connection $routes ${path}_to_lut [get_pins $launch/Q] $lut_in
    record_connection $routes clock_to_$path $clock $source
    foreach {check delay_type} {setup max hold min} {
        set options [list -from $source -through $lut_in -to $sink -delay_type $delay_type\
                          -max_paths 1 -no_report_unconstrained]
        set selected [get_timing_paths {*}$options]
        if {[llength $selected] != 1} {error "Expected one $check path for $path"}
        set fields [list $path $check]
        foreach key {CORNER STARTPOINT_PIN ENDPOINT_PIN DATAPATH_DELAY SLACK} {
            lappend fields [get_property $key $selected]
        }
        puts $summary [join $fields "\t"]
        report_timing {*}$options -path_type full_clock_expanded -input_pins -file "${path}-${check}.rpt"
    }
}
close $routes
close $summary
report_route_status -file route-status.rpt
write_sdf -mode sta -process_corner slow slow.sdf
write_sdf -mode sta -process_corner fast fast.sdf
