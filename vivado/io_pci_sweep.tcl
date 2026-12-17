# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 2 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {
    error "Expected Vivado 2026.2 build 6713330, a routed checkpoint and a test plan"
}
open_checkpoint [lindex $argv 0]
if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
set source [open [lindex $argv 1] r]
if {[gets $source] ne "case\tport\tstandard"} {error "Unexpected PCI case header"}
set cases {}
set port_names {}
while {[gets $source row] >= 0} {
    lassign [split $row "\t"] case port standard
    set obj [get_ports -filter [format {NAME == "%s"} $port]]
    if {[llength $obj] != 1 || $standard ni {LVCMOS33 PCI33_3} ||
            [dict exists $cases $case $port]} {
        error "Unexpected port or standard for $case at $port"
    }
    dict set cases $case $port $standard
    dict set port_names $port $obj
}
close $source

set nets [get_nets -hierarchical]
set routes [get_property ROUTE $nets]
set cells [get_cells -hierarchical]
set placements [get_property LOC $cells]
set pins {}
foreach {name obj} $port_names {
    dict set pins $name [get_property PACKAGE_PIN $obj]
}
report_route_status -file route-status.rpt
set log [open settings.tsv w]
puts $log "case\tport\tpin\tstandard"
foreach {case values} $cases {
    if {[dict size $values] != [dict size $port_names]} {error "Incomplete standards in $case"}
    foreach {name standard} $values {
        set obj [get_ports -filter [format {NAME == "%s"} $name]]
        set_property IOSTANDARD $standard $obj
        if {[get_property DIRECTION $obj] eq "OUT"} {
            reset_property DRIVE $obj
            reset_property SLEW $obj
        }
        if {[get_property IOSTANDARD $obj] ne $standard ||
                [get_property PACKAGE_PIN $obj] ne [dict get $pins $name]} {
            error "Unexpected I/O properties for $name in $case"
        }
    }
    if {[get_property ROUTE $nets] ne $routes || [get_property LOC $cells] ne $placements} {
        error "Placement or physical routes changed in $case"
    }
    write_bitstream "$case.bit"
    foreach {name standard} $values {
        puts $log "$case\t$name\t[dict get $pins $name]\t$standard"
    }
    flush $log
}
close $log
