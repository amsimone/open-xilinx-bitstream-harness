# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc < 1 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Unexpected Vivado"}
proc snapshot {label} {
    set output [open "$label-pips.txt" w]
    foreach pip [lsort -unique [get_pips -of_objects [get_nets -hierarchical]]] {puts $output $pip}
    close $output
    report_route_status -file "$label-route.rpt"
}
proc lut_inputs {cell} {
    set result {}
    foreach pin [get_pins -leaf -of_objects $cell -filter {DIRECTION == IN}] {
        set physical [get_bel_pins -of_objects $pin]
        if {[llength $physical] != 1} {error "Expected a unique physical LUT pin for $pin"}
        lappend result "[file tail $pin]:[file tail $physical]"
    }
    return [lsort $result]
}
set cases [open cases.txt w]
set endpoints [open endpoints.tsv w]
puts $endpoints "case\tmonitor_input\tnet"
set inputs [list {DI[0]} {DADDR[0]} CONVST DWE DEN RESET CONVSTCLK]
if {$argc > 1} {set inputs [lrange $argv 1 end]}
if {[llength $inputs] != [llength [lsort -unique $inputs]]} {error "Repeated XADC input"}
set index 0
foreach port $inputs {
    if {![regexp {^(DI\[(1[0-5]|[0-9])\]|DADDR\[[0-6]\]|CONVST|DWE|DEN|RESET|CONVSTCLK|DCLK)$} $port]} {
        error "Unexpected XADC input $port"
    }
    open_checkpoint [lindex $argv 0]
    if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
    set adc [get_cells -hierarchical -filter {REF_NAME == XADC}]
    if {[llength $adc] != 1 || [get_property LOC $adc] ne "XADC_X0Y0"} {error "Expected the Basys 3 XADC"}
    set input [get_pins -of_objects $adc -filter [format {REF_PIN_NAME == "%s"} $port]]
    set net [get_nets -of_objects $input]
    if {[llength $input] != 1 || [llength $net] != 1} {error "Expected one driven pin $port"}
    if {$index == 0} {snapshot baseline}
    set cells [get_cells -hierarchical]
    set placement [list [get_property LOC $cells] [get_property BEL $cells]]
    set unchanged [get_nets -hierarchical -filter [format {NAME != "%s"} $net]]
    set routes [get_property ROUTE $unchanged]
    set locked {}
    foreach sink [get_pins -quiet -leaf -of_objects $net -filter {DIRECTION == IN}] {
        set cell [get_cells -of_objects $sink]
        if {![string match LUT* [get_property REF_NAME $cell]] || [dict exists $locked $cell]} {continue}
        set pins [lut_inputs $cell]
        dict set locked $cell [list $pins [get_property INIT $cell]]
        set_property LOCK_PINS $pins $cell
    }
    route_design -unroute -nets $net
    disconnect_net -net $net -objects $input
    if {[llength [get_pins -quiet -leaf -of_objects $net -filter {DIRECTION == IN}]]} {route_design -nets $net}
    if {$placement ne [list [get_property LOC $cells] [get_property BEL $cells]] ||
            [get_property ROUTE $unchanged] ne $routes} {error "Placement or non-target routes changed"}
    dict for {cell settings} $locked {
        if {[list [lut_inputs $cell] [get_property INIT $cell]] ne $settings} {
            error "Effective LUT inputs or initialization changed"
        }
    }
    set label [format "round-%02d" [incr index]]
    snapshot $label
    write_checkpoint "$label.dcp"
    puts $cases $label
    puts $endpoints "$label\t$port\t$net"
    flush $cases
    flush $endpoints
    close_design
}
close $cases
close $endpoints
