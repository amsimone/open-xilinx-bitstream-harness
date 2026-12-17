# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 3 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, Verilog source, pin constraints and placement table"
}
lassign $argv source constraints placements
read_verilog $source
read_xdc $constraints
synth_design -top dsp_pipeline_probe -part [xc7_part]
set file [open $placements r]
if {[gets $file] ne "site\tAREG\tACASCREG\tBREG\tBCASCREG"} {error "Unexpected placement header"}
set expected {}
while {[gets $file row] >= 0} {
    lassign [split $row "\t"] site a ac b bc
    set key [list $a $ac $b $bc]
    if {[dict exists $expected $key]} {error "Duplicate DSP register layout key $key"}
    dict set expected $key $site
}
close $file
set dsps [get_cells -hierarchical -filter {REF_NAME == DSP48E1}]
if {[llength $dsps] != [dict size $expected]} {error "Unexpected number of DSP cells"}
set placements {}
foreach dsp $dsps {
    set key {}
    foreach property {AREG ACASCREG BREG BCASCREG} {
        lappend key [get_property $property $dsp]
    }
    set site [dict get $expected $key]
    if {[dict exists $placements $site]} {error "Duplicate requested DSP site $site"}
    dict set placements $site $dsp
    set_property LOC $site $dsp
}
set design [current_design]
set_property CFGBVS VCCO $design
set_property CONFIG_VOLTAGE 3.3 $design
set_property BITSTREAM.GENERAL.COMPRESS FALSE $design
set_property BITSTREAM.GENERAL.CRC DISABLE $design
set_property BITSTREAM.SEU.ESSENTIALBITS NO $design
opt_design
place_design
route_design
dict for {site dsp} $placements {
    if {[get_property LOC $dsp] ne $site} {error "DSP placement changed at $site"}
}
write_checkpoint reference.dcp
