# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc < 1 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Unexpected Vivado"}
proc pips {label} {
    set report [open "$label-pips.txt" w]
    foreach pip [lsort -unique [get_pips -of_objects [get_nets -hierarchical]]] {puts $report $pip}
    close $report
    report_route_status -file "$label-route.rpt"
}
proc lut_pin_map {cell} {
    set mapping {}
    foreach logical [get_pins -leaf -of_objects $cell -filter {DIRECTION == IN}] {
        set physical [get_bel_pins -of_objects $logical]
        if {[llength $physical] != 1} {error "Expected one physical input pin for $logical"}
        lappend mapping "[file tail $logical]:[file tail $physical]"
    }
    return [lsort $mapping]
}
set outputs {}
for {set i 0} {$i < 16} {incr i} {lappend outputs [format {DO[%d]} $i]}
lappend outputs DRDY
set selected [expr {$argc == 1 ? $outputs : [lrange $argv 1 end]}]
for {set i 0} {$i < 8} {incr i} {lappend outputs [format {ALM[%d]} $i]}
for {set i 0} {$i < 5} {incr i} {lappend outputs [format {CHANNEL[%d]} $i]}
lappend outputs BUSY EOC EOS JTAGBUSY JTAGLOCKED JTAGMODIFIED OT
if {[llength [lsort -unique $selected]] != [llength $selected]} {error "Repeated XADC output"}
foreach port $selected {
    if {$port ni $outputs} {error "Unexpected XADC output $port"}
}
set cases [open endpoints.tsv w]
puts $cases "case\toutput\tsink\talternate_net\tlut_pin_map"
set generation [open cases.txt w]
set first 1
foreach port $selected {
    open_checkpoint [lindex $argv 0]
    if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
    set adc [get_cells -hierarchical -filter {REF_NAME == XADC}]
    if {[llength $adc] != 1 || [get_property LOC $adc] ne "XADC_X0Y0"} {error "Expected a single XADC"}
    set output [get_pins -of_objects $adc -filter [format {REF_PIN_NAME == "%s"} $port]]
    set den [get_pins -of_objects $adc -filter {REF_PIN_NAME == DEN}]
    set original [get_nets -of_objects $output]
    set alternate [get_nets -of_objects $den]
    set sink [get_pins -leaf -of_objects $original -filter {DIRECTION == IN}]
    set sink_cell [get_cells -of_objects $sink]
    if {[llength $output] != 1 || [llength $original] != 1 || [llength $alternate] != 1 ||
            [llength $sink] != 1 || ![string match LUT* [get_property REF_NAME $sink_cell]]} {
        error "Expected one existing LUT sink for $port"
    }
    if {$first} {
        pips baseline
        set first 0
    }
    set all_cells [get_cells -hierarchical]
    set placement [list [get_property LOC $all_cells] [get_property BEL $all_cells]]
    set unchanged [get_nets -hierarchical -filter [format {NAME != "%s" && NAME != "%s"} $original $alternate]]
    set routes [get_property ROUTE $unchanged]
    set locks [lut_pin_map $sink_cell]
    set init [get_property INIT $sink_cell]
    set_property LOCK_PINS $locks $sink_cell
    route_design -unroute -nets $original
    disconnect_net -net $original -objects $sink
    connect_net -net $alternate -objects $sink
    route_design -nets $alternate
    if {$placement ne [list [get_property LOC $all_cells] [get_property BEL $all_cells]] ||
            [get_property ROUTE $unchanged] ne $routes || [lut_pin_map $sink_cell] ne $locks ||
            [get_property INIT $sink_cell] ne $init} {error "Placement, effective LUT inputs, initialization or non-target routes changed"}
    set label [format "round-%02d" [expr {[lsearch -exact $outputs $port] + 1}]]
    pips $label
    write_checkpoint "$label.dcp"
    puts $cases "$label\t$port\t$sink\t$alternate\t[join $locks ,]"
    puts $generation $label
    flush $cases
    flush $generation
    close_design
}
close $cases
close $generation
