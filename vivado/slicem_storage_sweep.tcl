# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 2 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, a routed storage bank, and an INIT matrix"
}
lassign $argv checkpoint matrix
open_checkpoint $checkpoint
set design [current_design]
if {[get_property PART $design] ne [xc7_part] ||
        [get_property BITSTREAM.GENERAL.COMPRESS $design] ||
        ![string equal -nocase [get_property BITSTREAM.GENERAL.CRC $design] "Disable"]} {
    error "Unexpected part or bitstream options"
}
set parts {LUT6 RAMS64E RAMS32 SRLC32E SRL16E}
set addr [dict create RAMS64E {ADR0 ADR1 ADR2 ADR3 ADR4 ADR5} RAMS32 {ADR0 ADR1 ADR2 ADR3 ADR4} \
                      SRLC32E {{A[0]} {A[1]} {A[2]} {A[3]} {A[4]}} SRL16E {A0 A1 A2 A3}]
set blocks [dict create]
set updates [dict create]
set counts [dict create]
set placement [open actual.tsv w]
puts $placement "cell\tsite\tbel\tref"
foreach type $parts {
    set selected [get_cells -quiet -hierarchical -filter "REF_NAME == $type && NAME =~ u_*"]
    if {![llength $selected]} {continue}
    foreach cell $selected site [get_property LOC $selected] bel [get_property BEL $selected] {
        set name [lindex [split $cell /] 0]
        if {[dict exists $blocks $name]} {error "Repeated placed storage cell $name"}
        dict set blocks $name $cell
        if {$type ne "LUT6"} {
            dict set updates $name 1
        }
        puts $placement [join [list $name $site $bel $type] "\t"]
    }
    if {[dict exists $addr $type]} {
        foreach pin [dict get $addr $type] {
            set logical [get_pins -of_objects $selected -filter [format {REF_PIN_NAME == "%s"} $pin]]
            foreach physical [get_bel_pins -of_objects $logical] {
                dict incr counts [list $type $pin [lindex [split $physical /] end]]
            }
        }
    }
}
close $placement
set pins [open address-pins.tsv w]
puts $pins "ref\tlogical_pin\tphysical_pin\tcount"
dict for {key value} $counts {puts $pins [join [concat $key [list $value]] "\t"]}
close $pins

set cells [dict values $blocks]
set nets [get_nets -hierarchical]
set locs [get_property LOC $cells]
set bels [get_property BEL $cells]
set paths [get_property ROUTE $nets]
set file [open $matrix r]
set header [gets $file]
if {$header ne "case\tcell\tinit"} {error "Invalid storage INIT matrix header"}
set cases {}
while {[gets $file row] >= 0} {
    lassign [split $row "\t"] case name init
    if {![regexp {^[a-z0-9_]+$} $case] || ![dict exists $updates $name] || [dict exists $cases $case $name]} {
        error "Unexpected storage cell at $case/$name"
    }
    dict set cases $case $name $init
}
close $file
set log [open settings.tsv w]
puts $log $header
dict for {case rows} $cases {
    if {[dict size $rows] != [dict size $updates]} {error "Missing storage cell in $case"}
    set groups {}
    dict for {name init} $rows {
        dict lappend groups $init $name
    }
    dict for {init names} $groups {
        set group [get_cells -quiet $names]
        if {[llength $group] != [llength $names]} {error "Cannot resolve the grouped storage cells in $case"}
        set_property INIT $init $group
        set measured [get_property INIT $group]
        if {![string equal -nocase $measured [lrepeat [llength $group] $init]]} {
            error "INIT did not retain its requested value in $case"
        }
    }
    if {[get_property ROUTE $nets] ne $paths || [get_property LOC $cells] ne $locs ||
            [get_property BEL $cells] ne $bels} {error "An INIT change modified the storage bank placement or routes"}
    write_bitstream "$case.bit"
    dict for {name init} $rows {puts $log [join [list $case $name $init] "\t"]}
    flush $log
}
close $log
