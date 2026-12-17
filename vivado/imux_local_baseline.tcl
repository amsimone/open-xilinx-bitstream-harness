# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]] ||
        $argc ni {1 2} || ($argc == 2 && [lindex $argv 1] ne "outgoing")} {
    error "Expected the pinned Vivado and Basys 3 constraints"
}
set outgoing [expr {$argc == 2}]
read_verilog probe.v
read_xdc [lindex $argv 0]
synth_design -top imux_local_probe -part [xc7_part]
set file [open choices.tsv]
gets $file
set choices {}
while {[gets $file line] >= 0} {
    lassign [split $line \t] driver source_site source_bel sink sink_site sink_bel pin tile mux wire feature
    set output_port [expr {[string match "*5FF" $source_bel] ? "Q" : "O"}]
    set input_port I0
    set lock "I0:$pin"
    if {$driver eq $sink} {
        set input_port I1
        set other [expr {$pin eq "A1" ? "A2" : "A1"}]
        set lock "I0:$other I1:$pin"
        set_property ALLOW_COMBINATORIAL_LOOPS TRUE [get_nets -of_objects [get_pins "$driver/$output_port"]]
    }
    set_property LOCK_PINS $lock [get_cells $sink]
    lappend choices [list $driver $source_site $source_bel $sink $sink_site $sink_bel $pin $tile $mux $wire $feature $input_port $output_port]
}
close $file
set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property BITSTREAM.GENERAL.COMPRESS FALSE [current_design]
set_property BITSTREAM.GENERAL.CRC DISABLE [current_design]
opt_design
place_design
route_design
set data [open targets.tsv w]
puts $data "net\tmux\tsource_node\tsink_node\tsource\tsink\torientation\trow\tmux_pip"
set matches [open switch-observations.tsv w]
if {$outgoing} {
    puts $matches "feature\tmode\troute"
    set intended [open intended.tsv w]
    puts $intended "net\tselected_pip"
} else {
    puts $matches "feature\tmatching_pip\troute"
}
foreach item $choices {
    lassign $item driver source_site source_bel sink sink_site sink_bel pin tile mux wire feature input_port output_port
    set source [get_cells $driver]
    set destination [get_cells $sink]
    if {[get_property LOC $source] ne $source_site || [get_property LOC $destination] ne $sink_site ||
        ![string match "*.$source_bel" [get_property BEL $source]] ||
        ![string match "*.$sink_bel" [get_property BEL $destination]]} {
        error "The local source or receiver moved in $feature"
    }
    set input [get_pins "$sink/$input_port"]
    if {[lindex [split [get_bel_pins -of_objects $input] /] end] ne $pin} {error "The sink LUT pin changed in $feature"}
    set net [get_nets -of_objects [get_pins "$driver/$output_port"]]
    if {[llength $net] != 1 || [get_pins -leaf -of_objects $net -filter {DIRECTION == IN}] ne [list $input]} {
        error "The local source does not exclusively drive its intended test net in $feature"
    }
    regexp {CLBLL_([LR])_(X[0-9]+Y([0-9]+))} $tile -> side xy y
    set int_tile "INT_${side}_$xy"
    set expected "$int_tile/INT_$side.$wire->>$mux"
    set route [lindex [get_property ROUTE $net] 0]
    set pips [get_pips -of_objects $net]
    set matching [expr {$expected in $pips}]
    if {$outgoing} {
        set baseline [lsearch -all -inline $pips "$int_tile/INT_$side.$wire->>*"]
        if {[llength $baseline] != 1 || $matching} {
            set mode [expr {$matching ? "already-routed" : "missing-source"}]
            puts $matches [join [list $feature $mode $route] \t]
            continue
        }
        set original [lindex $baseline 0]
        set mux [lindex [split $original >] end]
        puts $matches [join [list $feature candidate $route] \t]
        puts $intended [join [list $net $expected] \t]
    } else {
        puts $matches [join [list $feature $matching $route] \t]
        if {!$matching} {continue}
        set original $expected
    }
    puts $data [join [list $net "$int_tile/$mux" [lindex $route 0] [lindex $route end] \
        $driver $sink $side [expr {$y / 50}] $original] \t]
}
close $matches
close $data
if {$outgoing} {close $intended}
report_route_status -file route-status.rpt
write_checkpoint baseline.dcp
write_bitstream baseline.bit
