# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 1 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {
    error "Expected Vivado 2026.2 build 6713330 and the Basys 3 constraints"
}
read_verilog bank.v
read_xdc [lindex $argv 0]
synth_design -top dsp_pattern_bank -part [xc7_part]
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
write_checkpoint bank.dcp

set cells [get_cells -hierarchical -filter {REF_NAME == DSP48E1}]
set placements [get_property LOC $cells]
set by_site {}
foreach cell $cells location $placements {
    if {[dict exists $by_site $location]} {error "Two DSPs are placed at $location"}
    dict set by_site $location $cell
}
set nets [get_nets -hierarchical]
set routes [get_property ROUTE $nets]
set source [open cases.tsv r]
if {[gets $source] ne "case\tsite\tmask\tpattern"} {error "Bad DSP case header"}
set cases {}
while {[gets $source row] >= 0} {
    lassign [split $row "\t"] case site mask pattern
    if {![dict exists $by_site $site] || [dict exists $cases $case $site]} {
        error "Unexpected DSP location $site in $case"
    }
    dict set cases $case $site [list $mask $pattern]
}
close $source
set log [open settings.tsv w]
puts $log "case\tsite\tmask\tpattern"
foreach {case settings} $cases {
    if {[dict size $settings] != [llength $cells]} {error "Incomplete DSP case $case"}
    foreach {site values} $settings {
        lassign $values mask pattern
        set cell [get_cells [dict get $by_site $site]]
        set_property -dict [list MASK "48'h$mask" PATTERN "48'h$pattern"] $cell
        if {[string toupper [get_property MASK $cell]] ne "48'H$mask" ||
                [string toupper [get_property PATTERN $cell]] ne "48'H$pattern" ||
                [get_property USE_PATTERN_DETECT $cell] ne "PATDET"} {
            error "Unexpected DSP properties at $site in $case"
        }
        puts $log "$case\t$site\t$mask\t$pattern"
    }
    if {[get_property LOC $cells] ne $placements || [get_property ROUTE $nets] ne $routes} {
        error "Placement or physical routes changed in $case"
    }
    write_bitstream "$case.bit"
    flush $log
}
close $log
