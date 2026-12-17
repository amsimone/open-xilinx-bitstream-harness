# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 2 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado, a checkpoint and a case table"}
lassign $argv checkpoint matrix
open_checkpoint $checkpoint
if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
set by_site {}
foreach cell [get_cells -hierarchical -filter {REF_NAME == ISERDESE2}] {
    dict set by_site [get_property LOC $cell] $cell
}
set sites [lsort [dict keys $by_site]]
if {$sites ni {{ILOGIC_X0Y11 ILOGIC_X0Y12} {ILOGIC_X0Y3 ILOGIC_X0Y4}}} {
    error "Unexpected ISERDES placement"
}
set clock [get_cells -hierarchical -filter {REF_NAME == MMCME2_ADV || REF_NAME == MMCME2_BASE}]
if {[llength $clock] != 1 || [get_property CLKOUT0_DIVIDE_F $clock] != 10.0} {error "Unexpected serial clock"}
set cells [lsort [get_cells -hierarchical]]
set nets [lsort [get_nets -hierarchical]]
set ports [lsort [get_ports]]
set location [get_property LOC $cells]
set bels [get_property BEL $cells]
set routes [get_property ROUTE $nets]
set pins [get_property PACKAGE_PIN $ports]
set plan [open $matrix r]
set results [open settings.tsv w]
set header "case\twidth0\trate0\twidth1\trate1\tdivide"
if {[gets $plan] ne $header} {error "Unexpected ISERDES matrix"}
puts $results "$header\tresult"
while {[gets $plan line] >= 0} {
    lassign [split $line "\t"] name width0 rate0 width1 rate1 divide
    set result generated
    if {[catch {
        if {![regexp {^[a-z0-9_]+$} $name]} {error "Invalid case $name"}
        foreach site $sites width [list $width0 $width1] rate [list $rate0 $rate1] {
            set expected_ratio [expr {$rate eq "DDR" ? $width/2 : $width}]
            if {10 * $expected_ratio != $divide} {error "CLKDIV does not match $site width and rate"}
            set target [dict get $by_site $site]
            if {[get_property DATA_RATE $target] ne $rate} {error "Requested rate differs from the routed primitive at $site"}
            if {[get_property DATA_WIDTH $target] != $width} {set_property DATA_WIDTH $width $target}
            if {[get_property DATA_WIDTH $target] != $width || [get_property DATA_RATE $target] ne $rate} {
                error "Unexpected effective mode at $site"
            }
        }
        if {[get_property CLKOUT1_DIVIDE $clock] != $divide} {set_property CLKOUT1_DIVIDE $divide $clock}
        if {[get_property CLKOUT1_DIVIDE $clock] != $divide} {error "Unexpected clock divisor"}
        if {[get_property LOC $cells] ne $location || [get_property BEL $cells] ne $bels ||
            [get_property ROUTE $nets] ne $routes || [get_property PACKAGE_PIN $ports] ne $pins} {
            error "Physical design changed at $name"
        }
        write_bitstream "$name.bit"
    } message]} {
        set result rejected
        puts "Rejected $name: $message"
    }
    puts $results "$line\t$result"
    flush $results
}
close $results
close $plan
