# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
set source_dir [file dirname [file normalize [info script]]]
set part [xc7_part]
if {[version -short] ne "2026.2" ||
        ![regexp {SW Build ([0-9]+)} [version] -> vivado_build] ||
        $vivado_build ne "6713330"} {
    error "This experiment requires Vivado 2026.2 SW build 6713330; found [version]"
}

read_verilog [file join $source_dir timing_probe.v]
read_xdc [file join $source_dir basys3.xdc]
synth_design -top timing_probe -part $part

# The switch inputs and LED have no synchronous external timing requirement.
set_false_path -from [get_ports {switch0 switch1}]
set_false_path -to [get_ports led]

opt_design
place_design
route_design

set capture [get_pins capture/D]
set summary [open paths.tsv w]
puts $summary "check\tcorner\tstartpoint\tendpoint\tdatapath_ns\tslack_ns"

foreach launch {launch0 launch1} {
    set source [get_pins $launch/C]
    foreach {check delay_type} {setup max hold min} {
        set path [get_timing_paths -from $source -to $capture -delay_type $delay_type -max_paths 1 -no_report_unconstrained]
        if {[llength $path] != 1} {
            error "Expected a constrained $check path from $launch to capture"
        }
        set fields [list $check]
        foreach key {CORNER STARTPOINT_PIN ENDPOINT_PIN DATAPATH_DELAY SLACK} {
            lappend fields [get_property $key $path]
        }
        puts $summary [join $fields "\t"]
    }
    report_timing -from $source -to $capture -delay_type min_max -path_type full_clock_expanded \
        -input_pins -file "$launch.rpt"
}
close $summary

report_route_status -file route-status.rpt
report_timing_summary -file timing.rpt
write_checkpoint routed.dcp
write_sdf -mode sta -process_corner slow slow.sdf
write_sdf -mode sta -process_corner fast fast.sdf
