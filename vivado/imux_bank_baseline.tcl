# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 1 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado and the Basys 3 XDC"
}
lassign $argv xdc
read_verilog imux_bank.v
read_xdc $xdc
synth_design -top imux_bank -part [xc7_part]
set placements [open placements.tsv r]
set header [gets $placements]
if {$header ne "source\tsource_site\tsink\tsink_site\tsink_tile\tsink_bel_pin\torientation\trow"} {
    error "Unexpected input mux bank placement table"
}
set plan {}
while {[gets $placements line] >= 0} {
    lassign [split $line "\t"] source source_site sink sink_site tile pin side row
    set target [get_cells $sink]
    if {[llength $target] != 1} {error "Missing test sink $sink"}
    set_property LOCK_PINS "I0:$pin" $target
    lappend plan [list $source $source_site $sink $sink_site $tile $pin $side $row]
}
close $placements
set design [current_design]
set_property CFGBVS VCCO $design
set_property CONFIG_VOLTAGE 3.3 $design
set_property BITSTREAM.GENERAL.COMPRESS FALSE $design
set_property BITSTREAM.GENERAL.CRC DISABLE $design
set_property BITSTREAM.SEU.ESSENTIALBITS NO $design
opt_design
place_design
route_design
report_route_status -file route-status.rpt
set out [open targets.tsv w]
puts $out "net\tmux\tsource_node\tsink_node\tsource\tsink\torientation\trow\tmux_pip"
foreach entry $plan {
    lassign $entry source source_site sink sink_site tile pin side row
    set driver [get_cells $source]
    set receiver [get_cells $sink]
    if {[get_property LOC $driver] ne $source_site || [get_property LOC $receiver] ne $sink_site ||
            ![string match "*.A6LUT" [get_property BEL $receiver]]} {
        error "Unexpected routed IMUX endpoints at $sink"
    }
    set input [get_pins "$sink/I0"]
    if {[lindex [split [get_bel_pins -of_objects $input] /] end] ne $pin} {
        error "The physical IMUX sink pin changed at $sink"
    }
    set net [get_nets -of_objects [get_pins "$source/Q"]]
    if {[llength $net] != 1 || $input ni [get_pins -leaf -of_objects $net -filter {DIRECTION == IN}]} {
        error "The routed IMUX net no longer joins its endpoints at $sink"
    }
    set route [lindex [get_property ROUTE $net] 0]
    set start [lindex $route 0]
    set finish [lindex $route end]
    set mux [lindex $route end-1]
    if {![regexp {^INT_[LR]_X[0-9]+Y[0-9]+/IMUX(_L)?[0-9]+$} $mux]} {
        error "The route at $sink misses the intended input mux: $route"
    }
    set selected {}
    foreach pip [get_pips -of_objects $net] {
        if {[string match "[file dirname $mux]/*->[file tail $mux]" $pip] ||
                [string match "[file dirname $mux]/*->>[file tail $mux]" $pip]} {
            lappend selected $pip
        }
    }
    if {[llength $selected] != 1} {error "Cannot identify the selected IMUX PIP at $sink"}
    puts $out [join [list $net $mux $start $finish $source $sink $side $row [lindex $selected 0]] "\t"]
}
close $out
write_checkpoint baseline.dcp
write_bitstream baseline.bit
