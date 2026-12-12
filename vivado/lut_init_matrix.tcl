if {$argc != 5} {
    error "Expected checkpoint, part, site, two pin pairs, and a list of INIT values"
}
lassign $argv checkpoint part expected_site expected_pins values
set expected_pins [lsort $expected_pins]
if {[version -short] ne "2026.2" ||
        ![regexp {SW Build ([0-9]+)} [version] -> build] ||
        $build ne "6713330"} {
    error "This experiment requires Vivado 2026.2 SW build 6713330; found [version]"
}

open_checkpoint $checkpoint
set design [current_design]
set lut [get_cells probe_lut]
if {[get_property PART $design] ne $part ||
        [llength $lut] != 1 ||
        [get_property REF_NAME $lut] ne "LUT2" ||
        [get_property LOC $lut] ne $expected_site ||
        [get_property BEL $lut] ne "SLICEL.A6LUT" ||
        [get_property INIT $lut] ne "4'h6"} {
    error "Checkpoint is not the expected placed LUT2 baseline"
}

proc input_pin_map {lut} {
    set result {}
    foreach logical_pin {I0 I1} {
        set physical_pin [get_bel_pins -of_objects [get_pins "$lut/$logical_pin"]]
        if {[llength $physical_pin] != 1} {
            error "Expected one physical BEL pin for $lut/$logical_pin"
        }
        lappend result "$logical_pin:[file tail $physical_pin]"
    }
    return [lsort $result]
}

if {[input_pin_map $lut] ne $expected_pins} {
    error "Checkpoint does not have the expected physical pin map"
}
set nets [get_nets -hierarchical]
set route [get_property ROUTE $nets]
set_property BITSTREAM.GENERAL.COMPRESS FALSE $design
set_property BITSTREAM.GENERAL.CRC DISABLE $design
set_property BITSTREAM.SEU.ESSENTIALBITS NO $design

set manifest [open experiment.tsv w]
puts $manifest "vivado\t[version -short]"
puts $manifest "vivado_build\t$build"
puts $manifest "part\t$part"
puts $manifest "site\t$expected_site"
puts $manifest "input_pin_map\t$expected_pins"
foreach value $values {
    if {![regexp {^[0-9A-F]$} $value]} {
        error "Expected one hexadecimal LUT2 INIT digit"
    }
    set_property INIT "4'h$value" $lut
    if {[get_property LOC $lut] ne $expected_site ||
            [get_property BEL $lut] ne "SLICEL.A6LUT" ||
            [input_pin_map $lut] ne $expected_pins || [get_property ROUTE $nets] ne $route} {
        error "Changing INIT moved the LUT, changed its pin map, or changed routing"
    }
    set directory "init-$value"
    file mkdir $directory
    write_bitstream -bin_file [file join $directory lut_probe.bit]
    puts $manifest "$directory\t[get_property INIT $lut]"
}
close $manifest
