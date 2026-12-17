# Change drive, slew and input pull settings while preserving routed I/O pins.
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
set out [get_ports led]
set in [get_ports switch0]
if {[get_property PART [current_design]] ne [xc7_part] ||
        [get_property PACKAGE_PIN $out] ne "U16" ||
        [get_property PACKAGE_PIN $in] ne "V17" ||
        [get_property IOSTANDARD $in] ne "LVCMOS33" ||
        [get_property IOSTANDARD $out] ne "LVCMOS33"} {
    error "Expected the Basys 3 LVCMOS33 timing-probe I/O placement"
}
set nets [get_nets -hierarchical]
set routes [get_property ROUTE $nets]
report_route_status -file route-status.rpt
set facts [open io-cases.tsv w]
puts $facts "case\tdrive\tslew\tpull\toutput_pin\tinput_pin"
foreach {case drive slew pull} {
    baseline 12 SLOW NONE
    drive4 4 SLOW NONE
    drive8 8 SLOW NONE
    drive16 16 SLOW NONE
    fast 12 FAST NONE
    pullup 12 SLOW PULLUP
    pulldown 12 SLOW PULLDOWN
    held_out 8 FAST PULLUP
} {
    set_property DRIVE $drive $out
    set_property SLEW $slew $out
    set_property PULLTYPE $pull $in
    set effective_drive [get_property DRIVE $out]
    set effective_slew [string toupper [get_property SLEW $out]]
    set effective_pull [string toupper [get_property PULLTYPE $in]]
    if {$effective_pull eq {}} {
        set effective_pull NONE
    }
    if {$effective_drive != $drive || $effective_slew ne $slew || $effective_pull ne $pull} {
        error "$case settings are $effective_drive/$effective_slew/$effective_pull, expected $drive/$slew/$pull"
    }
    if {[get_property ROUTE $nets] ne $routes} {
        error "I/O settings changed routing in $case"
    }
    puts $facts "$case\t$drive\t$slew\t$pull\t[get_property PACKAGE_PIN $out]\t[get_property PACKAGE_PIN $in]"
    flush $facts
    write_bitstream "$case.bit"
}
close $facts
