# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
set source_dir [file dirname [file normalize [info script]]]
set part [xc7_part]

set vivado_version [version -short]
if {$vivado_version ne "2026.2" ||
        ![regexp {SW Build ([0-9]+)} [version] -> vivado_build] ||
        $vivado_build ne "6713330"} {
    error "This experiment requires Vivado 2026.2 SW build 6713330; found [version]"
}

read_verilog [file join $source_dir lut_probe.v]
# XC7_XDC names the board constraints for clk, switch0, switch1 and led; the default is the Basys 3 file.
set xdc [file join $source_dir basys3.xdc]
if {[info exists ::env(XC7_XDC)]} {set xdc $::env(XC7_XDC)}
read_xdc $xdc
synth_design -top lut_probe -part $part
opt_design
place_design
route_design

set design [current_design]
set_property BITSTREAM.GENERAL.COMPRESS FALSE $design
set_property BITSTREAM.GENERAL.CRC DISABLE $design
set_property BITSTREAM.SEU.ESSENTIALBITS YES $design

report_route_status -file route-status.rpt
report_timing_summary -file timing.rpt

set tiles [get_tiles]
set grid [open tile-grid.tsv w]
puts $grid "tile\ttype\tx\ty"
foreach name [get_property NAME $tiles] type [get_property TYPE $tiles] \
        x [get_property GRID_POINT_X $tiles] y [get_property GRID_POINT_Y $tiles] {
    puts $grid [join [list $name $type $x $y] "\t"]
}
close $grid

set lut [get_cells probe_lut]
if {[llength $lut] != 1 || [get_property REF_NAME $lut] ne "LUT2"} {
    error "Expected one preserved LUT2 named probe_lut"
}

set nets [get_nets -hierarchical]
set route [get_property ROUTE $nets]
set location [list [get_property LOC $lut] [get_property BEL $lut] [get_property LOCK_PINS $lut]]

set metadata [open experiment.tsv w]
puts $metadata "vivado\t$vivado_version"
puts $metadata "vivado_build\t$vivado_build"
puts $metadata "part\t$part"
puts $metadata "lut\t$lut"
puts $metadata "loc\t[lindex $location 0]"
puts $metadata "bel\t[lindex $location 1]"
puts $metadata "lock_pins\t[lindex $location 2]"
puts $metadata "baseline_init\t[get_property INIT $lut]"

proc write_fixture {directory} {
    file mkdir $directory
    write_checkpoint [file join $directory routed.dcp]
    write_bitstream -bin_file -logic_location_file [file join $directory lut_probe.bit]
}

write_fixture baseline

# Flip INIT bit zero in the already routed design.
set_property INIT 4'h7 $lut
if {$route ne [get_property ROUTE $nets] ||
        $location ne [list [get_property LOC $lut] [get_property BEL $lut] [get_property LOCK_PINS $lut]]} {
    error "Changing LUT INIT also changed placement, pin mapping, or routing"
}
puts $metadata "variant_init\t[get_property INIT $lut]"
close $metadata

write_fixture variant
