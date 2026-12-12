if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Unexpected Vivado version"}
open_checkpoint [lindex $argv 0]
set cell [get_cells -hierarchical -filter {REF_NAME == DSP48E1 && LOC == DSP48_X0Y8}]
if {[llength $cell] != 1} {error "Expected the routed DSP48E1 at X0Y8"}
set nets [get_nets -hierarchical]
set routes [get_property ROUTE $nets]
report_route_status -file route-status.rpt
set plan [open plan.tsv r]
gets $plan
set log [open settings.tsv w]
puts $log "case\tmask\tpattern\tmode"
while {[gets $plan row] >= 0} {
    lassign [split $row "\t"] case mask pattern mode
    set_property -dict [list MASK "48'h$mask" PATTERN "48'h$pattern" USE_PATTERN_DETECT $mode] $cell
    if {[string toupper [get_property MASK $cell]] ne "48'H$mask" ||
            [string toupper [get_property PATTERN $cell]] ne "48'H$pattern" ||
            [get_property USE_PATTERN_DETECT $cell] ne $mode || [get_property ROUTE $nets] ne $routes ||
            [get_property LOC $cell] ne "DSP48_X0Y8"} {error "Unexpected DSP settings or routing in $case"}
    write_bitstream "$case.bit"
    puts $log [join [list $case $mask $pattern $mode] "\t"]
    flush $log
}
close $plan
close $log
