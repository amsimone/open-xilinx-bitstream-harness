# Apply I/O standard cases to every port of a routed checkpoint and write one bitstream per case.
# The settings table has rows: case, property, value. A case sets IOSTANDARD first, then its other port
# properties in table order; INTERNAL_VREF rows go on every I/O bank in use. Each case starts from the
# checkpoint's own port properties. Settings Vivado rejects, and cases whose bitstream fails, go to rejected.tsv.
# A property written <port>.<property> applies to that port only; other rows apply to the ports matching the
# optional pattern argument, comma-separated (all ports by default).
# With the fourth argument "reroute", a case whose setting changes routing (pseudo-differential standards) is
# routed again and written; the checkpoint is then reopened for the next case. Only I/O tile changes of such cases
# count, which decode_io_standard_sweep.py checks tile by tile.
# Usage: vivado -mode batch -source io_standard_sweep.tcl -tclargs <checkpoint> <settings.tsv> [port pattern] [reroute]
if {$argc < 2 || $argc > 4 || [version -short] ne "2026.2"} {error "Expected pinned Vivado, a checkpoint and a settings table"}
lassign $argv checkpoint matrix pattern mode
if {$pattern eq ""} {set pattern *}
set pattern [split $pattern ,]
open_checkpoint $checkpoint
set_property SEVERITY {Warning} [get_drc_checks {NSTD-1 UCIO-1 IOSTDTYPE-1}]
set ports [get_ports]
set banks [get_iobanks -of_objects $ports]
set properties {IOSTANDARD DRIVE SLEW IN_TERM PULLTYPE IBUF_LOW_PWR DIFF_TERM}
proc port_defaults {ports properties} {
    set base {}
    foreach port $ports {
        foreach property $properties {dict set base [get_property NAME $port] $property [get_property $property $port]}
    }
    return $base
}
set base [port_defaults $ports $properties]
set routes [get_property ROUTE [get_nets -hierarchical]]
set file [open $matrix r]
gets $file
set cases {}
set order {}
while {[gets $file row] >= 0} {
    lassign [split $row "\t"] case property value
    if {![dict exists $cases $case]} {lappend order $case}
    dict lappend cases $case [list $property $value]
}
close $file
set rejected [open rejected.tsv a]
foreach case $order {
    if {[file exists $case.bit]} {continue}
    foreach bank $banks {reset_property -quiet INTERNAL_VREF $bank}
    foreach port $ports {
        foreach property [lrange $properties 1 end] {reset_property -quiet $property $port}
        set_property IOSTANDARD [dict get $base [get_property NAME $port] IOSTANDARD] $port
        foreach property [lrange $properties 1 end] {
            set value [dict get $base [get_property NAME $port] $property]
            if {$value ne ""} {set_property -quiet $property $value $port}
        }
    }
    set settings [dict get $cases $case]
    set settings [concat [lsearch -all -inline -glob -index 0 $settings *IOSTANDARD] \
        [lsearch -all -inline -not -glob -index 0 $settings *IOSTANDARD]]
    set failed 0
    foreach entry $settings {
        lassign $entry property value
        if {$property eq "INTERNAL_VREF"} {
            set objects $banks
        } elseif {[string first . $property] > 0} {
            lassign [split $property .] port property
            set objects [get_ports $port]
        } else {
            set objects [get_ports $pattern]
        }
        if {[catch {set_property $property $value $objects} message]} {
            puts $rejected [join [list $case $property $value [string map {"\n" " "} $message]] "\t"]
            set failed 1
        }
    }
    if {$failed} {flush $rejected; continue}
    if {[get_property ROUTE [get_nets -hierarchical]] ne $routes} {
        # The setting changed routing (BLVDS_25 on an OBUFDS); skip the case, or route and write it in reroute mode,
        # and start again from the checkpoint.
        if {$mode eq "reroute" && ![catch {route_design} message] && ![catch {write_bitstream -force $case.bit} message]} {
            puts $rejected [join [list $case - - "rerouted"] "\t"]
        } else {
            puts $rejected [join [list $case - - "routes changed"] "\t"]
            file delete -force $case.bit
        }
        flush $rejected
        close_design
        open_checkpoint $checkpoint
        set_property SEVERITY {Warning} [get_drc_checks {NSTD-1 UCIO-1 IOSTDTYPE-1}]
        set ports [get_ports]
        set banks [get_iobanks -of_objects $ports]
        set base [port_defaults $ports $properties]
        set routes [get_property ROUTE [get_nets -hierarchical]]
        continue
    }
    if {[catch {write_bitstream -force $case.bit} message]} {
        puts $rejected [join [list $case - - [string map {"\n" " "} $message]] "\t"]
    }
    flush $rejected
}
close $rejected
