# Isolate capture FF initialization, reset value, reset timing and clock polarity.
# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 1} {
    error "Expected the routed SLICE_X0Y2/AFF checkpoint"
}
set checkpoint [lindex $argv 0]
if {[version -short] ne "2026.2" ||
        ![regexp {SW Build ([0-9]+)} [version] -> build] ||
        $build ne "6713330"} {
    error "This experiment requires Vivado 2026.2 SW build 6713330"
}

set manifest [open experiment.tsv w]
puts $manifest "vivado\t[version -short]"
puts $manifest "vivado_build\t$build"
puts $manifest "part\t[xc7_part]"
puts $manifest "site\tSLICE_X0Y2"
puts $manifest "bel\tSLICEL.AFF"

foreach {name primitive reset_pin init clock_inverted} {
    baseline FDRE R 0 0
    init1    FDRE R 1 0
    set_low  FDSE S 0 0
    async    FDCE CLR 0 0
    inverted FDRE R 0 1
} {
    open_checkpoint $checkpoint
    set design [current_design]
    set old [get_cells probe_ff]
    if {[get_property PART $design] ne [xc7_part] ||
            [get_property LOC $old] ne "SLICE_X0Y2" ||
            [get_property BEL $old] ne "SLICEL.AFF"} {
        error "Expected Basys 3 capture FF at SLICE_X0Y2/AFF"
    }

    if {$primitive ne "FDRE"} {
        set wiring [dict create]
        foreach name_in {C CE D Q R} {
            dict set wiring $name_in [get_property NAME [get_nets -of_objects [get_pins "$old/$name_in"]]]
        }
        route_design -unroute
        remove_cell $old
        create_cell -reference $primitive probe_ff
        set ff [get_cells probe_ff]
        foreach name_in {C CE D Q R} {
            set pin $name_in
            if {$name_in eq "R"} {
                set pin $reset_pin
            }
            connect_net -net [get_nets [dict get $wiring $name_in]] -objects [get_pins "$ff/$pin"]
        }
        set_property INIT "1'b$init" $ff
        place_cell [list $ff SLICE_X0Y2/AFF]
        route_design
    } else {
        set ff $old
        set_property INIT "1'b$init" $ff
        if {$clock_inverted} {
            set_property IS_C_INVERTED "1'b1" $ff
        }
    }

    if {[get_property LOC $ff] ne "SLICE_X0Y2" ||
            [get_property BEL $ff] ne "SLICEL.AFF" ||
            [get_property REF_NAME $ff] ne $primitive ||
            [get_property INIT $ff] ne "1'b$init"} {
        error "Vivado did not preserve the intended capture FF configuration for $name"
    }
    set_property BITSTREAM.GENERAL.COMPRESS FALSE $design
    set_property BITSTREAM.GENERAL.CRC DISABLE $design
    set_property BITSTREAM.SEU.ESSENTIALBITS NO $design
    report_route_status -file "$name-route.rpt"
    write_bitstream -bin_file "$name.bit"
    puts $manifest "$name\t$primitive INIT=$init inverted_clock=$clock_inverted"
    flush $manifest
    close_design
}
close $manifest
