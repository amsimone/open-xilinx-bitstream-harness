# Reimplement the physical netlist and constraints exported by FASM2BELs.
# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
read_verilog replay.v
synth_design -top replay -part [xc7_part]
if {"exact-lookups" in $argv} {
    proc replay_exact_get_cells {name} {
        if {[dict exists $::replay_cell_cache $name]} {return [dict get $::replay_cell_cache $name]}
        set found [get_cells -quiet $name]
        if {[llength $found] != 1} {set found [get_cells *$name]}
        dict set ::replay_cell_cache $name $found
        return $found
    }
    proc replay_exact_get_pins {name} {
        set found [get_pins -quiet $name]
        if {[llength $found] != 1} {set found [get_pins *$name]}
        return $found
    }
    set ::replay_cell_cache [dict create]
    set replay_started [clock milliseconds]
    source -notrace replay.tcl
    puts "Replay constraint application milliseconds: [expr {[clock milliseconds] - $replay_started}]"
} else {
    source replay.tcl
}
create_clock -period 10.0 [get_ports clk]
set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property BITSTREAM.GENERAL.COMPRESS FALSE [current_design]
set_property BITSTREAM.GENERAL.CRC DISABLE [current_design]
set_property BITSTREAM.SEU.ESSENTIALBITS NO [current_design]
if {"allow-lut-count-over-part-limit" in $argv} {
    puts "Replay option: drc.disableLUTOverUtilError 1 (LUT cell count above the xc7a35t limit allowed)"
    set_param drc.disableLUTOverUtilError 1
}
place_design
if {[file isfile wide-mux-placements.tsv]} {
    set placements [open wide-mux-placements.tsv r]
    if {[gets $placements] ne "cell\tsite\tbel"} {error "Unexpected wide mux placement table"}
    while {[gets $placements row] >= 0} {
        lassign [split $row \t] name site bel
        set cell [get_cells -quiet -filter [format {NAME == "%s"} $name]]
        if {[llength $cell] != 1 || [get_property LOC $cell] ne $site ||
                ![string match "*.$bel" [get_property BEL $cell]]} {
            error "Wide mux cell $name did not retain its placement at $site/$bel"
        }
    }
    close $placements
}
route_design
report_route_status -file route-status.rpt
report_timing_summary -file timing.rpt
write_checkpoint replay.dcp
write_bitstream -bin_file replay.bit
if {"readable-edif" in $argv} {
    write_edif replay.edf
}
