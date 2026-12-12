# Change the two DSP output pipeline registers on one routed placement.
if {$argc != 2} {
    error "Expected a routed checkpoint and DSP site"
}
lassign $argv checkpoint site
open_checkpoint $checkpoint
set dsp [get_cells -hierarchical -filter "REF_NAME == DSP48E1 && LOC == $site"]
if {[llength $dsp] != 1} {
    error "Expected one DSP48E1 at $site"
}
set routes [get_property ROUTE [get_nets -hierarchical]]
report_route_status -file route-status.rpt
foreach {m p} {0 0 0 1 1 0 1 1} {
    set_property -dict [list MREG $m PREG $p] $dsp
    if {[get_property MREG $dsp] != $m || [get_property PREG $dsp] != $p ||
        [get_property ROUTE [get_nets -hierarchical]] ne $routes} {
        error "DSP settings or routing changed unexpectedly"
    }
    write_bitstream "m${m}_p${p}.bit"
}
