# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]] ||
        $argc ni {1 2} || ($argc == 2 && [lindex $argv 1] ne "clock")} {
    error "Expected pinned Vivado, the Basys 3 constraints and optional clock-pin mode"
}
set clock_pins [expr {$argc == 2}]
set top [expr {$clock_pins ? "local_clock_bank" : "gfan_clock_bank"}]
set port [expr {$clock_pins ? "C" : "I0"}]
set label [expr {$clock_pins ? "selector" : "gfan"}]
file copy -force [info script] baseline-driver.tcl
read_verilog probe.v
read_xdc [lindex $argv 0]
synth_design -top $top -part [xc7_part]
set file [open choices.tsv r]
gets $file
set choices {}
while {[gets $file line]>=0} {
    set row [split $line \t]
    lassign $row net buf sink pin tile mux channel
    if {!$clock_pins} {set_property LOCK_PINS "I0:$pin I1:A1" [get_cells $sink]}
    lappend choices $row
}
close $file
set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property BITSTREAM.GENERAL.COMPRESS FALSE [current_design]
set_property BITSTREAM.GENERAL.CRC DISABLE [current_design]
opt_design
place_design
route_design
set output [open clock-routes.tsv w]
puts $output "net\tsink\ttile\t$label\tchannel\tswitch\troute"
foreach row $choices {
    lassign $row name buffer sink pin tile mux channel
    set net [get_nets -of_objects [get_pins "$buffer/O"]]
    set receiver [get_pins "$sink/$port"]
    if {[llength $net] != 1 || $receiver ni [get_pins -leaf -of_objects $net -filter {DIRECTION == IN}]} {
        error "Expected the point-to-point clock-to-fabric path $name"
    }
    set pip [lsearch -all -inline [get_pips -of_objects $net] "$tile/*.GCLK*->>$mux"]
    if {[llength $pip] != 1 || [file tail [get_bel_pins -of_objects $receiver]] ne $pin} {
        error "The placed path does not use $tile/$mux at $pin"
    }
    puts $output [join [list $net $sink $tile $mux $channel $pip [get_property ROUTE $net]] \t]
}
close $output
report_route_status -file route-status.rpt
write_checkpoint baseline.dcp
write_bitstream baseline.bit
