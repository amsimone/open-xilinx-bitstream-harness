# Compare the A FF's direct LUT output with its routed bypass at one Basys 3 site.
# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 2} {
    error "Expected a relocated LUT probe checkpoint and destination slice"
}
lassign $argv checkpoint site
if {[version -short] ne "2026.2" ||
        ![regexp {SW Build ([0-9]+)} [version] -> build] ||
        $build ne "6713330"} {
    error "This experiment requires Vivado 2026.2 SW build 6713330"
}
open_checkpoint $checkpoint
set design [current_design]
set lut [get_cells probe_lut]
set ff [get_cells probe_ff]
if {[get_property PART $design] ne [xc7_part] ||
        [get_property LOC $lut] ne $site ||
        [get_property BEL $lut] ne "SLICEL.A6LUT"} {
    error "Expected the Basys 3 A6LUT at the selected site"
}

set d [get_pins probe_ff/D]
set lut_out [get_nets -of_objects [get_pins probe_lut/O]]
set external [get_nets -of_objects [get_pins probe_lut/I0]]
if {[get_nets -of_objects $d] ne $lut_out || [llength $external] != 1} {
    error "The original data source or alternate source is missing"
}

set_property BITSTREAM.GENERAL.COMPRESS FALSE $design
set_property BITSTREAM.GENERAL.CRC DISABLE $design
set_property BITSTREAM.SEU.ESSENTIALBITS NO $design
set log [open experiment.tsv w]
puts $log "vivado\t[version -short]"
puts $log "vivado_build\t$build"
puts $log "part\t[get_property PART $design]"
puts $log "site\t$site"
puts $log "bel\tSLICEL.AFF"

route_design -unroute
place_cell [list $ff "$site/AFF"]
route_design
if {[get_property LOC $ff] ne $site || [get_property BEL $ff] ne "SLICEL.AFF"} {
    error "Capture FF moved from the selected BEL"
}
puts $log "local_source\t[get_property NAME $lut_out]"
puts $log "local_route\t[get_property ROUTE $lut_out]"
report_route_status -file local-route.rpt
write_checkpoint local.dcp
write_bitstream -bin_file local.bit

route_design -unroute
disconnect_net -net $lut_out -objects $d
connect_net -net $external -objects $d
route_design
if {[get_property LOC $ff] ne $site || [get_property BEL $ff] ne "SLICEL.AFF"} {
    error "Capture FF moved during the bypass experiment"
}
puts $log "bypass_source\t[get_property NAME $external]"
puts $log "bypass_route\t[get_property ROUTE $external]"
report_route_status -file bypass-route.rpt
write_checkpoint bypass.dcp
write_bitstream -bin_file bypass.bit
close $log
