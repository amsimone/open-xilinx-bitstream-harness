# Add an ICAPE2 at each of the two sites to one routed baseline, in every width, and write the bitstreams.
if {$argc != 2 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado, a baseline checkpoint and a site"}
lassign $argv input site
if {$site ni {ICAP_X0Y0 ICAP_X0Y1}} {error "Unknown site $site"}
open_checkpoint $input
if {[get_property PART [current_design]] ne "xc7a35tcpg236-1"} {error "Unexpected part"}
set existing [lsort [get_cells -hierarchical -filter {IS_PRIMITIVE}]]
set initial [list [get_property LOC $existing] [get_property BEL $existing]]
set clock [get_nets -of_objects [get_pins -of_objects [get_cells -hierarchical -filter {REF_NAME == BUFG}] -filter {DIRECTION == OUT}]]
if {[llength $clock] != 1} {error "Expected one global clock"}
set constants [get_nets {<const0> <const1>}]
if {[llength $constants] != 2} {error "Missing constant nets"}
set shared [concat $clock $constants]
set others {}
foreach net [lsort [get_nets -hierarchical]] {if {$net ni $shared && [get_property TYPE $net] ni {GROUND POWER GLOBAL_CLOCK}} {lappend others $net}}
set stable [get_property ROUTE $others]
if {$site eq "ICAP_X0Y0"} {write_bitstream base.bit; report_route_status -file base-route.rpt}
create_cell -reference ICAPE2 cfg_probe
set icap [get_cells cfg_probe]
set_property -dict {DONT_TOUCH TRUE ICAP_WIDTH X32} $icap
connect_net -net $clock -objects [get_pins cfg_probe/CLK]
connect_net -net [get_nets {<const1>}] -objects [get_pins {cfg_probe/CSIB cfg_probe/RDWRB}]
connect_net -net [get_nets {<const0>}] -objects [get_pins -of_objects $icap -filter {REF_PIN_NAME =~ I\[*\]}]
place_cell [list $icap $site/ICAP]
route_design -preserve
if {[get_property ROUTE $others] ne $stable || [list [get_property LOC $existing] [get_property BEL $existing]] ne $initial} {
    error "The baseline changed"
}
if {[get_property LOC $icap] ne $site} {error "The ICAP moved"}
report_route_status -file $site-route.rpt
write_checkpoint $site.dcp
foreach width {X32 X16 X8} {
    set_property ICAP_WIDTH $width $icap
    write_bitstream $site-$width.bit
}
