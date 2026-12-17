# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 2 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, a routed single-port RAM32 bank, and an INIT matrix"
}
lassign $argv checkpoint matrix
open_checkpoint $checkpoint
set design [current_design]
if {[get_property PART $design] ne [xc7_part] ||
        [get_property BITSTREAM.GENERAL.COMPRESS $design] ||
        ![string equal -nocase [get_property BITSTREAM.GENERAL.CRC $design] "Disable"]} {
    error "Unexpected part or bitstream options"
}
set cells [get_cells -hierarchical -filter {NAME =~ u_* && REF_NAME == RAMS32}]
set parents [get_cells -hierarchical -filter {NAME =~ u_* && REF_NAME == RAM32X1S}]
set physical [open ram32-cells.txt w]
foreach cell [lsort $cells] {
    if {![regexp {^u_[0-9]+/SP$} $cell]} {error "Unexpected RAMS32 cell $cell"}
    puts $physical [lindex [split $cell /] 0]
}
close $physical

set file [open $matrix r]
set header [gets $file]
if {$header ne "case\tcell\tinit"} {error "Invalid RAM32 INIT matrix"}
set cases {}
while {[gets $file row] >= 0} {
    lassign [split $row "\t"] case name init
    if {![regexp {^[a-z0-9_]+$} $case] || ![regexp {^u_[0-9]+$} $name] ||
            ![regexp {^32'h[0-9A-F]{8}$} $init] || [dict exists $cases $case $name]} {
        error "Unexpected RAM32 settings at $case/$name"
    }
    dict set cases $case $name $init
}
close $file
set log [open settings.tsv w]
puts $log $header
dict for {case rows} $cases {
    if {[dict size $rows] != [llength $parents]} {error "Missing RAM32 settings in $case"}
    set groups {}
    dict for {name init} $rows {dict lappend groups $init $name}
    dict for {init names} $groups {
        if {[llength $names] == [llength $parents]} {
            set group $parents
        } else {
            set digits [string range [lindex $names 0] 2 end]
            set bucket [expr {[scan $digits %d] / 1000}]
            set pattern [expr {$bucket == 0 ? "u_???" : "u_${bucket}???"}]
            set group [get_cells -hierarchical -filter "REF_NAME == RAM32X1S && NAME =~ $pattern"]
        }
        if {[lsort $group] ne [lsort $names]} {error "The physical RAM macro group differs in $case"}
        set_property INIT $init $group
    }
    # The verifier checks absolute INIT and mode bits and compares full frames
    # against the unchanged routed baseline.
    write_bitstream "$case.bit"
    dict for {name init} $rows {puts $log "$case\t$name\t$init"}
    flush $log
}
close $log
