# Compare voltage-standard encodings on one placed and routed reference.
# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 1} {
    error "Expected the fixed-route timing-probe checkpoint"
}
if {[version -short] ne "2026.2" ||
        ![regexp {SW Build ([0-9]+)} [version] -> build] || $build ne "6713330"} {
    error "Expected Vivado 2026.2 SW build 6713330"
}
open_checkpoint [lindex $argv 0]
set ports [get_ports {clk switch0 switch1 led}]
set output [get_ports led]
if {[get_property PART [current_design]] ne [xc7_part] ||
        [llength $ports] != 4 || [llength [get_ports]] != 4 ||
        [get_property PACKAGE_PIN $output] ne "U16"} {
    error "Expected the fixed Basys 3 timing-probe I/O layout"
}
set pins [get_property PACKAGE_PIN $ports]
set nets [get_nets -hierarchical]
set initial_routes [get_property ROUTE $nets]
report_route_status -file route-status.rpt
set cases [open io-standards.tsv w]
puts $cases "case\tport\tpin\tstandard\tdrive\tslew"
foreach {case standard drive slew} {
    lvcmos33 LVCMOS33 4 SLOW
    lvcmos25 LVCMOS25 4 SLOW
    lvcmos18 LVCMOS18 4 SLOW
    lvcmos15 LVCMOS15 4 SLOW
    lvcmos12 LVCMOS12 4 SLOW
    lvttl LVTTL 4 SLOW
    lvcmos33_fast LVCMOS33 4 FAST
    lvcmos25_fast LVCMOS25 4 FAST
    lvcmos18_fast LVCMOS18 4 FAST
} {
    set_property IOSTANDARD $standard $ports
    set_property DRIVE $drive $output
    set_property SLEW $slew $output
    if {[get_property DRIVE $output] != $drive ||
            [string toupper [get_property SLEW $output]] ne $slew ||
            [get_property PACKAGE_PIN $ports] ne $pins ||
            [get_property ROUTE $nets] ne $initial_routes} {
        error "I/O controls or routes changed unexpectedly in $case"
    }
    foreach port $ports pin $pins measured [get_property IOSTANDARD $ports] {
        if {$measured ne $standard} {
            error "$port uses $measured, expected $standard in $case"
        }
        puts $cases "$case\t$port\t$pin\t$measured\t$drive\t$slew"
    }
    flush $cases
    write_bitstream "$case.bit"
}
close $cases
