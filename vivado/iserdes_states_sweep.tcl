# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 2 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, a routed DDR4 checkpoint and the serializer settings matrix"
}
lassign $argv checkpoint matrix
open_checkpoint $checkpoint
set design [current_design]
if {[get_property PART $design] ne [xc7_part] ||
        [get_property BITSTREAM.GENERAL.COMPRESS $design] ||
        ![string equal -nocase [get_property BITSTREAM.GENERAL.CRC $design] "Disable"]} {
    error "Unexpected serializer experiment part or bitstream settings"
}
set cells [get_cells -hierarchical]
set nets [get_nets -hierarchical]
set layout [list [get_property LOC $cells] [get_property BEL $cells] [get_property ROUTE $nets]]
set receivers {}
foreach cell [get_cells -hierarchical -filter {REF_NAME == ISERDESE2}] {
    if {[get_property DATA_WIDTH $cell] != 4 || [get_property DATA_RATE $cell] ne "DDR" ||
            [get_property IOBDELAY $cell] ne "NONE"} {error "Expected the direct-input DDR4 fixture"}
    dict set receivers [get_property LOC $cell] $cell
}
if {[dict size $receivers] != 2} {error "Expected the two routed serializer sites"}
set properties {INIT_Q1 INIT_Q2 INIT_Q3 INIT_Q4 SRVAL_Q1 SRVAL_Q2 SRVAL_Q3 SRVAL_Q4 NUM_CE IS_D_INVERTED}
set file [open $matrix r]
set header [gets $file]
if {[split $header "\t"] ne [concat case site $properties]} {error "Unexpected serializer matrix"}
set cases {}
while {[gets $file row] >= 0} {
    lassign [split $row "\t"] case site
    set values [lrange [split $row "\t"] 2 end]
    if {![regexp {^[a-z0-9_]+$} $case] || ![dict exists $receivers $site] ||
            [dict exists $cases $case $site] || [llength $values] != [llength $properties]} {
        error "Unexpected serializer settings at $case/$site"
    }
    dict set cases $case $site $values
}
close $file
set output [open settings.tsv w]
puts $output $header
dict for {case rows} $cases {
    if {[dict size $rows] != 2} {error "Missing serializer settings in $case"}
    dict for {site values} $rows {
        set cell [dict get $receivers $site]
        set settings {}
        foreach property $properties value $values {lappend settings $property $value}
        set_property -dict $settings $cell
        foreach property $properties value $values {
            set effective [get_property $property $cell]
            regsub {^1'b([01])$} $effective {\1} effective
            if {![string is integer -strict $effective] && [string is boolean -strict $effective]} {
                set effective [expr {!!$effective}]
            }
            if {$effective ne $value} {error "$property at $case/$site has value $effective, expected $value"}
        }
    }
    if {[list [get_property LOC $cells] [get_property BEL $cells] [get_property ROUTE $nets]] ne $layout} {
        error "The serializer placement or routing changed in $case"
    }
    write_bitstream "$case.bit"
    dict for {site values} $rows {puts $output [join [concat [list $case $site] $values] "\t"]}
    flush $output
}
close $output
