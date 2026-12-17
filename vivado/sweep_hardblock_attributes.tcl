# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 3 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, a routed checkpoint, a hard-block primitive, and a settings matrix"
}
lassign $argv checkpoint primitive matrix
if {$primitive ni {DSP48E1 RAMB36E1 IDELAYE2 XADC PHASER_IN_PHY PHASER_REF}} {error "Unsupported bank primitive $primitive"}
open_checkpoint $checkpoint
set design [current_design]
if {[get_property PART $design] ne [xc7_part] ||
        [get_property BITSTREAM.GENERAL.COMPRESS $design] ||
        ![string equal -nocase [get_property BITSTREAM.GENERAL.CRC $design] "Disable"]} {
    error "Unexpected experiment part or bitstream settings"
}
set blocks [get_cells -hierarchical -filter "REF_NAME == $primitive"]
set cells [get_cells -hierarchical]
set nets [get_nets -hierarchical]
set locations [get_property LOC $cells]
set bels [get_property BEL $cells]
set routes [get_property ROUTE $nets]
set by_site {}
foreach block $blocks site [get_property LOC $blocks] {
    if {[dict exists $by_site $site]} {error "Duplicate $primitive at $site"}
    dict set by_site $site [get_cells $block]
}
set file [open $matrix r]
set header [gets $file]
set columns [split $header "\t"]
if {[lrange $columns 0 1] ne {case site} || [llength $columns] < 3} {error "Invalid settings header"}
set properties [lrange $columns 2 end]
foreach property $properties {
    if {![regexp {^[A-Z][A-Z0-9_]*$} $property]} {error "Invalid hard-block property $property"}
}
set cases {}
while {[gets $file row] >= 0} {
    set fields [split $row "\t"]
    lassign $fields case site
    set values [lrange $fields 2 end]
    if {![regexp {^[a-z0-9_]+$} $case] || ![dict exists $by_site $site] ||
            [dict exists $cases $case $site] || [llength $values] != [llength $properties]} {
        error "Unexpected hard-block settings at $case/$site"
    }
    dict set cases $case $site $values
}
close $file
set out [open settings.tsv w]
puts $out $header
dict for {case rows} $cases {
    if {[dict size $rows] != [llength $blocks]} {error "Missing hard-block settings in $case"}
    dict for {site values} $rows {
        set block [dict get $by_site $site]
        set settings {}
        foreach property $properties value $values {lappend settings $property $value}
        set_property -dict $settings $block
        foreach property $properties value $values {
            set effective [get_property $property $block]
            if {[string is boolean -strict $value] && [string is boolean -strict $effective]} {
                set matches [expr {!$effective == !$value}]
            } else {
                set matches [string equal -nocase $effective $value]
            }
            if {!$matches} {
                error "$property at $case/$site has value $effective, expected $value"
            }
        }
    }
    if {[get_property ROUTE $nets] ne $routes || [get_property LOC $cells] ne $locations ||
            [get_property BEL $cells] ne $bels} {
        error "Hard-block placement or routes changed in $case"
    }
    write_bitstream "$case.bit"
    dict for {site values} $rows {puts $out [join [concat [list $case $site] $values] "\t"]}
    flush $out
}
close $out
