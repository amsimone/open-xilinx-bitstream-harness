if {$argc ni {1 2} || ($argc == 2 && [lindex $argv 1] ne "reset") ||
        [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, Basys 3 constraints and optional reset mode"
}
set sink_pin [expr {$argc == 2 ? "R" : "C"}]
if {[file normalize [info script]] ne [file normalize baseline-driver.tcl]} {
    file copy -force [info script] baseline-driver.tcl
}
read_verilog imux_bank.v
read_xdc [lindex $argv 0]
synth_design -top fabric_clock_probe -part xc7a35tcpg236-1
set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property BITSTREAM.GENERAL.COMPRESS FALSE [current_design]
set_property BITSTREAM.GENERAL.CRC DISABLE [current_design]
opt_design
place_design
route_design

set locations [open placements.tsv r]
if {[gets $locations] ne "net\tdriver_site\tsink_site"} {error "Unexpected placements.tsv header"}
set expected {}
while {[gets $locations row] >= 0} {
    lassign [split $row \t] net driver sink
    dict set expected $net [list $driver $sink]
}
close $locations
set choices [open choices.tsv r]
if {[gets $choices] ne "net\tdriver\tsink\ttile\tmux\tsource"} {error "Unexpected choices.tsv header"}
set starts [open fabric-starts.tsv w]
while {[gets $choices row] >= 0} {
    lassign [split $row \t] logical driver sink tile mux source
    set cells [list [get_cells $driver] [get_cells $sink]]
    if {[get_property LOC $cells] ne [dict get $expected $logical]} {error "A fixture endpoint moved: $logical"}
    set net [get_nets -of_objects [get_pins $driver/O]]
    if {$net ne $logical || $net ne [get_nets -of_objects [get_pins $sink/$sink_pin]]} {
        error "Unexpected fabric endpoint $logical for register pin $sink_pin"
    }
    set route [lindex [get_property ROUTE $net] 0]
    set from [lsearch -inline -glob $route */*LOGIC_OUTS*]
    if {$from eq "" || "$tile/$mux" ni $route} {error "Unexpected fabric clock route for $logical: $route"}
    puts $starts [join [list $logical $from] \t]
}
close $choices
close $starts

report_route_status -file route-status.rpt
write_checkpoint baseline.dcp
write_bitstream baseline.bit
