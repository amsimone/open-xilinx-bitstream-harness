# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
set part [xc7_part]
set vivado_version [version -short]
if {$vivado_version ne "2026.2" ||
        ![regexp {SW Build ([0-9]+)} [version] -> vivado_build] ||
        $vivado_build ne "6713330"} {
    error "This experiment requires Vivado 2026.2 SW build 6713330; found [version]"
}
if {$argc < 1 || $argc > 3} {
    error "Provide the Basys 3 LUT probe routed checkpoint and optional destination site and pin map"
}
set checkpoint [lindex $argv 0]
open_checkpoint $checkpoint
set design [current_design]
if {[get_property PART $design] ne $part} {
    error "Expected a routed checkpoint for $part"
}

set lut [get_cells probe_lut]
if {[llength $lut] != 1 || [get_property REF_NAME $lut] ne "LUT2" ||
        [get_property INIT $lut] ne "4'h6"} {
    error "Expected preserved probe_lut (LUT2, INIT 4'h6)"
}

proc input_pin_map {lut} {
    set pin_map {}
    foreach logical_pin {I0 I1} {
        set physical_pin [get_bel_pins -of_objects [get_pins "$lut/$logical_pin"]]
        if {[llength $physical_pin] != 1} {
            error "Expected one physical BEL pin for $lut/$logical_pin"
        }
        lappend pin_map "$logical_pin:[file tail $physical_pin]"
    }
    return $pin_map
}

set source_site [get_property LOC $lut]
set source_pins [input_pin_map $lut]
set requested_pins $source_pins
if {$argc >= 2} {
    set target_site [lindex $argv 1]
    set site [get_sites -quiet $target_site]
    if {[llength $site] != 1 || $target_site eq $source_site ||
            [get_property SITE_TYPE $site] ne "SLICEL"} {
        error "Expected a different SLICEL site, received '$target_site'"
    }
    if {$argc == 3} {
        set requested_pins [lsort [lindex $argv 2]]
        if {![regexp {^I0:A([1-6]) I1:A([1-6])$} $requested_pins -> pin0 pin1] || $pin0 eq $pin1} {
            error "Expected two distinct physical pins in an I0:A1 I1:A4 pair"
        }
    }
    route_design -unroute
    place_cell [list $lut "$target_site/A6LUT"]
    set_property LOCK_PINS $requested_pins $lut
    route_design
    if {[get_property LOC $lut] ne $target_site || [input_pin_map $lut] ne $requested_pins} {
        error "Relocation did not use the chosen site and LUT input-pin map"
    }
    write_checkpoint relocated.dcp
}

set nets [get_nets -hierarchical]
set route [get_property ROUTE $nets]
set location [list [get_property LOC $lut] [get_property BEL $lut] [get_property LOCK_PINS $lut]]
set pin_map [input_pin_map $lut]

set metadata [open experiment.tsv w]
puts $metadata "vivado\t$vivado_version"
puts $metadata "vivado_build\t$vivado_build"
puts $metadata "part\t$part"
puts $metadata "lut\t$lut"
puts $metadata "loc\t[lindex $location 0]"
puts $metadata "bel\t[lindex $location 1]"
puts $metadata "lock_pins\t[lindex $location 2]"
puts $metadata "source_site\t$source_site"
puts $metadata "source_input_pin_map\t$source_pins"
puts $metadata "input_pin_map\t$pin_map"

set_property BITSTREAM.GENERAL.COMPRESS FALSE $design
set_property BITSTREAM.GENERAL.CRC DISABLE $design
set_property BITSTREAM.SEU.ESSENTIALBITS NO $design

# Hold out INIT B. Compared with INIT 6, it toggles entries 0, 2, and 3.
foreach {name init} {baseline 6 flip0 7 flip1 4 flip2 2 flip3 E holdout B} {
    set_property INIT "4'h$init" $lut
    if {$route ne [get_property ROUTE $nets] || $pin_map ne [input_pin_map $lut] ||
            $location ne [list [get_property LOC $lut] [get_property BEL $lut] [get_property LOCK_PINS $lut]]} {
        error "Changing LUT INIT also changed placement, pin constraints, or routing"
    }
    puts $metadata "$name\t[get_property INIT $lut]"
    file mkdir $name
    write_bitstream -bin_file [file join $name lut_probe.bit]
}
close $metadata

# Keep a Vivado-generated reference with configuration CRC enabled for board testing.
set_property INIT 4'h6 $lut
set_property BITSTREAM.GENERAL.CRC ENABLE $design
file mkdir board-reference
write_bitstream -bin_file [file join board-reference lut_probe.bit]
