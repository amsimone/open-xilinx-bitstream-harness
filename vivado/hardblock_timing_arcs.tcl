# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc ni {2 3} || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Unexpected Vivado or scope"}
set heldout [expr {$argc == 3 && [lindex $argv 0] eq "registered-dsp"}]
if {$heldout} {
    lassign [lrange $argv 1 end] checkpoint directory
    set fixtures [list [list $checkpoint $directory DSP48E1]]
} elseif {$argc == 2} {
    lassign $argv dsp ram
    set fixtures [list [list $dsp dsp DSP48E1] [list $ram ram RAMB36E1]]
} else {
    error "Unknown timing fixture scope"
}
foreach fixture $fixtures {
    lassign $fixture checkpoint directory reference
    open_checkpoint $checkpoint
    if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
    set cells [get_cells -hierarchical -filter "REF_NAME == $reference"]
    if {[llength $cells] == 0} {error "No $reference in the selected checkpoint"}
    set properties [open "$directory/native-cells.tsv" w]
    puts $properties "cell\tsite\tref\tregistered_fields"
    foreach cell [lsort -dictionary $cells] {
        if {$reference eq "DSP48E1"} {
            set keys {AREG ACASCREG A_INPUT BREG BCASCREG B_INPUT ADREG DREG MREG PREG USE_DPORT USE_MULT USE_PATTERN_DETECT}
        } else {
            set keys {DOA_REG DOB_REG RAM_MODE READ_WIDTH_A READ_WIDTH_B WRITE_WIDTH_A WRITE_WIDTH_B}
        }
        set effective {}
        foreach key $keys {lappend effective "$key=[get_property $key $cell]"}
        puts $properties [join [list $cell [get_property LOC $cell] $reference [join $effective ","]] "\t"]
    }
    close $properties
    report_route_status -file "$directory/native-route-status.rpt"
    write_sdf -mode sta -process_corner slow "$directory/native-slow.sdf"
    write_sdf -mode sta -process_corner fast "$directory/native-fast.sdf"
    if {$heldout} {
        if {[llength $cells] != 1} {error "Expected a single registered DSP"}
        set summary [open "$directory/native-paths.tsv" w]
        puts $summary "path\tcheck\tcorner\tstartpoint\tendpoint\tdatapath_ns\tslack_ns"
        foreach {label source sink} {input_a launch_a_reg/C {lane/kernel/A[0]} input_b launch_b_reg/C {lane/kernel/B[0]} output_p lane/kernel/CLK capture_reg/D} {
            set from [get_pins -hierarchical -filter [format {NAME == "%s"} $source]]
            set to [get_pins -hierarchical -filter [format {NAME == "%s"} $sink]]
            if {[llength $from] != 1 || [llength $to] != 1} {error "Expected timing endpoints for $label"}
            foreach {check type} {setup max hold min} {
                set path [get_timing_paths -from $from -to $to -delay_type $type -max_paths 1 -no_report_unconstrained]
                if {[llength $path] != 1} {error "Expected a constrained $check path for $label"}
                set row [list $label $check]
                foreach key {CORNER STARTPOINT_PIN ENDPOINT_PIN DATAPATH_DELAY SLACK} {
                    lappend row [get_property $key $path]
                }
                puts $summary [join $row "\t"]
            }
            report_timing -from $from -to $to -delay_type min_max -path_type full_clock_expanded \
                -input_pins -file "$directory/$label.rpt"
        }
        close $summary
    }
    close_design
}
