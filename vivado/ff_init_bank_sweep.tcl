# Sweep FDRE initialization and clock inversion with fixed routing and BELs.
# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 1} {
    error "Expected the Basys 3 fixture XDC"
}
if {[version -short] ne "2026.2" ||
        ![regexp {SW Build ([0-9]+)} [version] -> build] || $build ne "6713330"} {
    error "Expected Vivado 2026.2 SW build 6713330"
}
set request [open placements.tsv r]
if {[gets $request] ne "cell\tsite\tbel\ttile\ttile_type\tslot"} {
    error "Unexpected placement manifest"
}
set placements {}
set groups {}
while {[gets $request line] >= 0} {
    lassign [split $line "\t"] cell site bel tile type slot
    dict set placements $cell [list $site $bel]
    dict lappend groups $slot $cell
}
close $request
if {[dict size $groups] != 16} {
    error "Expected two slices with eight FF roles per tile"
}
read_verilog ff_bank.v
read_xdc [lindex $argv 0]
synth_design -top ff_bank -part [xc7_part] -flatten_hierarchy none
set cells [get_cells -hierarchical -filter {NAME =~ tested_* && REF_NAME == FDRE}]
if {[llength $cells] != [dict size $placements]} {
    error "Synthesis did not preserve all nominated FDREs"
}
foreach name $cells {
    lassign [dict get $placements $name] site bel
    set_property -dict [list BEL $bel LOC $site] [get_cells $name]
}
set design [current_design]
set_property CFGBVS VCCO $design
set_property CONFIG_VOLTAGE 3.3 $design
set_property BITSTREAM.GENERAL.COMPRESS FALSE $design
set_property BITSTREAM.GENERAL.CRC DISABLE $design
set_property BITSTREAM.SEU.ESSENTIALBITS NO $design
place_design
route_design
report_route_status -file route-status.rpt
write_checkpoint bank.dcp

set nets [get_nets -hierarchical]
set routes [get_property ROUTE $nets]
set locations [get_property LOC $cells]
set bels [get_property BEL $cells]
foreach cell $cells site $locations bel $bels {
    if {[dict get $placements $cell] ne [list $site [lindex [split $bel .] end]]} {
        error "Unexpected FDRE location for $cell"
    }
}

set request [open patterns.tsv r]
if {[gets $request] ne "case\tslot\tinit\tclock_inverted"} {
    error "Unexpected FF patterns manifest"
}
set cases {}
while {[gets $request line] >= 0} {
    lassign [split $line "\t"] case slot init inverted
    if {![regexp {^(zero|init_[0-9][0-9]|clock_even|clock_odd|held_out)$} $case] ||
            ![dict exists $groups $slot] || $init ni {0 1} || $inverted ni {0 1} ||
            [dict exists $cases $case $slot]} {
        error "Unexpected mutation row for $case"
    }
    dict set cases $case $slot [list $init $inverted]
}
close $request

foreach {case settings} $cases {
    if {[dict size $settings] != 16} {
        error "Incomplete FF settings in $case"
    }
    foreach {slot values} $settings {
        lassign $values init inverted
        set group [get_cells [dict get $groups $slot]]
        set_property -dict [list INIT "1'b$init" IS_C_INVERTED "1'b$inverted"] $group
    }
    if {[get_property ROUTE $nets] ne $routes ||
            [get_property LOC $cells] ne $locations || [get_property BEL $cells] ne $bels} {
        error "FF mutation changed routing or placement in $case"
    }
    write_bitstream "$case.bit"
}
