# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected Vivado 2026.2 build 6713330"
}
open_checkpoint reference.dcp
if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
set pins {V16 V17 U15 U16 U19 V19 E18 E19 W4 W5}
set buffers {}
set ports {}
for {set index 0} {$index < [llength $pins]} {incr index} {
    set cell [get_cells -hierarchical -filter [format {NAME == "io_pin[%d].buffer" && REF_NAME == IOBUF_INTERMDISABLE} $index]]
    set port [get_ports [format {pad[%d]} $index]]
    if {[llength $cell] != 1 || [llength $port] != 1 ||
            [get_property PACKAGE_PIN $port] ne [lindex $pins $index]} {
        error "Unexpected bidirectional pad at index $index"
    }
    lappend buffers $cell
    lappend ports $port
}
set cells [get_cells -hierarchical]
set nets [get_nets -hierarchical]
set loc [get_property LOC $cells]
set bels [get_property BEL $cells]
set routes [get_property ROUTE $nets]
set banks [get_iobanks {14 34}]
set vref [get_property INTERNAL_VREF $banks]
set log [open cases.tsv w]
puts $log "case\tpin\tuse_ibufdisable\tin_term"
foreach {name ibufdisable term} {
    baseline {TRUE} {NONE}
    constant_on {FALSE} {NONE}
    t_control {T_CONTROL} {NONE}
    split40 {TRUE} {UNTUNED_SPLIT_40}
    split50 {TRUE} {UNTUNED_SPLIT_50}
    split60 {TRUE} {UNTUNED_SPLIT_60}
    held_a {FALSE T_CONTROL TRUE TRUE T_CONTROL FALSE TRUE T_CONTROL FALSE TRUE}
           {UNTUNED_SPLIT_40 NONE UNTUNED_SPLIT_50 UNTUNED_SPLIT_60 NONE UNTUNED_SPLIT_40 UNTUNED_SPLIT_60 NONE UNTUNED_SPLIT_50 UNTUNED_SPLIT_60}
    held_b {T_CONTROL TRUE FALSE T_CONTROL TRUE FALSE T_CONTROL TRUE FALSE T_CONTROL}
           {NONE UNTUNED_SPLIT_50 UNTUNED_SPLIT_40 NONE UNTUNED_SPLIT_60 UNTUNED_SPLIT_50 NONE UNTUNED_SPLIT_60 UNTUNED_SPLIT_40 NONE}
} {
    if {[llength $ibufdisable] == 1} {set ibufdisable [lrepeat 10 [lindex $ibufdisable 0]]}
    if {[llength $term] == 1} {set term [lrepeat 10 [lindex $term 0]]}
    foreach cell $buffers port $ports selected $ibufdisable termination $term {
        set_property USE_IBUFDISABLE $selected $cell
        set_property IN_TERM $termination $port
        if {[get_property USE_IBUFDISABLE $cell] ne $selected ||
                [get_property IN_TERM $port] ne $termination ||
                [get_property IOSTANDARD $port] ne "SSTL15"} {
            error "I/O settings differ in $name at $port"
        }
    }
    if {[get_property ROUTE $nets] ne $routes || [get_property LOC $cells] ne $loc ||
            [get_property BEL $cells] ne $bels || [get_property INTERNAL_VREF $banks] ne $vref} {
        error "Physical design or bank settings differ in $name"
    }
    write_bitstream "$name.bit"
    foreach pin $pins selected $ibufdisable termination $term {
        puts $log [join [list $name $pin $selected $termination] "\t"]
    }
    flush $log
}
close $log
