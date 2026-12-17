# Implement a hard-block fixture at the same hard-block site as the open build.
# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
set route_only [expr {[lindex $argv end] eq "--route-only"}]
if {$route_only} {
    set argv [lrange $argv 0 end-1]
    set argc [llength $argv]
}
if {$argc ni {3 5 6}} {
    error "Expected source, constraints, top and optionally a primitive reference, site, BEL or --route-only"
}
lassign $argv source constraints top reference site bel
read_verilog $source
read_xdc $constraints
synth_design -top $top -part [xc7_part]
if {$argc >= 5} {
    set cell [get_cells -hierarchical -filter "REF_NAME == $reference"]
    if {[llength $cell] != 1} {
        error "Expected one $reference cell, got [llength $cell]"
    }
    if {$bel ne {}} {
        set_property BEL $bel $cell
    }
    set_property LOC $site $cell
}
set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property BITSTREAM.GENERAL.COMPRESS FALSE [current_design]
set_property BITSTREAM.GENERAL.CRC DISABLE [current_design]
set_property BITSTREAM.SEU.ESSENTIALBITS NO [current_design]
opt_design
place_design
route_design
report_route_status -file route-status.rpt
if {$argc >= 5} {
    report_property -all -file hardblock-properties.rpt $cell
} else {
    set out [open placed-ram-sites.tsv w]
    puts $out "cell\tsite"
    foreach ram [lsort -dictionary [get_cells -hierarchical -filter {REF_NAME == RAMB36E1}]] {
        puts $out "$ram\t[get_property LOC $ram]"
    }
    close $out
}
write_checkpoint reference.dcp
if {!$route_only} {
    write_bitstream -bin_file reference.bit
}
