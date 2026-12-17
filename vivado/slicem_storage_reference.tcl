# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 3 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, the open Verilog and XDC, and recorded SLICEM placements"
}
lassign $argv source xdc placement
read_verilog $source
read_xdc $xdc
synth_design -top slicem_storage_probe -part [xc7_part]
set file [open $placement r]
set header [gets $file]
if {$header ne "cell\tsite\tbel\tphysical_ref"} {error "Unexpected SLICEM placement header"}
set plan {}
while {[gets $file row] >= 0} {
    lassign [split $row "\t"] name site bel ref
    set cell [get_cells -hierarchical -filter [format {NAME == "%s"} $name]]
    if {[llength $cell] != 1 || [dict exists $plan $name]} {error "Unexpected SLICEM placement for $name"}
    set_property -dict [list LOC $site BEL $bel] $cell
    dict set plan $name [list $site $bel $ref]
}
close $file
set design [current_design]
set_property CFGBVS VCCO $design
set_property CONFIG_VOLTAGE 3.3 $design
set_property BITSTREAM.GENERAL.COMPRESS FALSE $design
set_property BITSTREAM.GENERAL.CRC DISABLE $design
set_property BITSTREAM.SEU.ESSENTIALBITS NO $design
opt_design
place_design
route_design
report_route_status -file route-status.rpt
set actual [open actual.tsv w]
puts $actual $header
dict for {name expected} $plan {
    lassign $expected site bel ref
    set base $name
    if {$ref in {RAMS32 RAMS64E}} {append base /SP}
    set cell [get_cells -hierarchical -filter [format {NAME == "%s"} $base]]
    if {[llength $cell] != 1 || [get_property LOC $cell] ne $site ||
            [get_property BEL $cell] ne "SLICEM.$bel" || [get_property REF_NAME $cell] ne $ref} {
        error "The routed Vivado storage cell differs from the open placement for $name"
    }
    puts $actual [join [concat $name $expected] "\t"]
}
close $actual
write_checkpoint reference.dcp
write_bitstream reference.bit
