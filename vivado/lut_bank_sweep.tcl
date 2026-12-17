# Build or reopen the fixed-pin LUT bank and apply the preregistered INIT patterns.
# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc ni {1 2}} {
    error "Expected the fixture XDC and optionally prepare to stop after routing"
}
if {[version -short] ne "2026.2" ||
        ![regexp {SW Build ([0-9]+)} [version] -> build] || $build ne "6713330"} {
    error "Expected Vivado 2026.2 SW build 6713330"
}
lassign $argv xdc mode

set req [open placements.tsv r]
if {[gets $req] ne "cell\tsite\tbel\ttile\ttile_type\tconfiguration_row"} {
    error "Unexpected LUT placement manifest header"
}
set requested {}
while {[gets $req line] >= 0} {
    lassign [split $line "\t"] name site bel
    dict set requested $name [list $site $bel]
}
close $req
set locked {I0:A1 I1:A2 I2:A3 I3:A4 I4:A5 I5:A6}

if {$mode in {prepare run}} {
    read_verilog lut_bank.v
    read_xdc $xdc
    synth_design -top lut_bank -part [xc7_part] -flatten_hierarchy none
    set names [get_cells -hierarchical -filter {NAME =~ lut_* && REF_NAME == LUT6}]
    if {[llength $names] != [dict size $requested]} {
        error "Synthesis did not preserve every requested LUT6"
    }
    foreach name $names {
        lassign [dict get $requested $name] site bel
        set cell [get_cells $name]
        set_property -dict [list BEL $bel LOC $site LOCK_PINS $locked] $cell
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
    if {$mode eq "prepare"} {
        return
    }
} else {
    open_checkpoint bank.dcp
}
set names [get_cells -hierarchical -filter {NAME =~ lut_* && REF_NAME == LUT6}]
set locations [get_property LOC $names]
set bels [get_property BEL $names]
if {[llength $names] != [dict size $requested]} {
    error "Checkpoint does not contain all requested LUTs"
}
foreach name $names site $locations bel $bels {
    if {[dict get $requested $name] ne [list $site [lindex [split $bel .] end]]} {
        error "Unexpected placement for $name"
    }
}
set pins [open pins.tsv w]
puts $pins "logical_pin\tphysical_pin\tcount"
for {set index 0} {$index < 6} {incr index} {
    set logical "I$index"
    set physical "A[expr {$index + 1}]"
    set logical_pins [get_pins -of_objects $names -filter "REF_PIN_NAME == $logical"]
    set physical_pins [get_bel_pins -of_objects $logical_pins]
    if {[llength $physical_pins] != [llength $names]} {
        error "Could not resolve every physical $logical pin"
    }
    foreach pin $physical_pins {
        if {[file tail $pin] ne $physical} {
            error "Expected $logical:$physical, found $pin"
        }
    }
    puts $pins "$logical\t$physical\t[llength $physical_pins]"
}
close $pins

set input [open patterns.tsv r]
set header [gets $input]
if {$header ni {"case\tinit" "case\tslot\tinit"}} {
    error "Unexpected LUT pattern manifest header"
}
set nets [get_nets -hierarchical]
set routes [get_property ROUTE $nets]
set slots {}
foreach name $names site $locations bel $bels {
    regexp {^SLICE_X([0-9]+)Y[0-9]+$} $site -> x
    set bel [lindex [split $bel .] end]
    set index [lsearch -exact {A6LUT B6LUT C6LUT D6LUT} $bel]
    if {$index < 0} {
        error "Unexpected LUT BEL $bel"
    }
    dict lappend slots [expr {4 * ($x % 2) + $index}] $name
}
set cases {}
while {[gets $input line] >= 0} {
    if {$header eq "case\tinit"} {
        lassign [split $line "\t"] name init
        set slot -1
    } else {
        lassign [split $line "\t"] name slot init
        if {![regexp {^[0-7]$} $slot]} {
            error "Unexpected LUT slot in $line"
        }
    }
    if {![regexp {^(zero|plane_[0-9][0-9]|held_out)$} $name] ||
            ![regexp {^64'h[0-9a-f]{16}$} $init] || [dict exists $cases $name $slot]} {
        error "Unexpected pattern $line"
    }
    dict set cases $name $slot $init
}
close $input
foreach {name values} $cases {
    if {$header eq "case\tinit"} {
        set_property INIT [dict get $values -1] $names
    } else {
        if {[dict size $values] != 8} {
            error "Pattern $name does not cover every LUT slot"
        }
        foreach {slot group} $slots {
            set_property INIT [dict get $values $slot] [get_cells $group]
        }
    }
    if {[get_property LOC $names] ne $locations || [get_property BEL $names] ne $bels ||
            [get_property ROUTE $nets] ne $routes} {
        error "INIT mutation changed placement or routing in $name"
    }
    write_bitstream "$name.bit"
}
