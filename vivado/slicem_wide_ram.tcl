if {$argc != 2 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, the bank XDC, and the INIT words for each width"
}
lassign $argv xdc matrix
set argv [list wide.v $xdc slicem_wide_ram]
set argc [llength $argv]
source [file join [file dirname [info script]] hardblock_probe.tcl]

set file [open $matrix r]
if {[gets $file] ne "case\twidth\tinit"} {error "Unexpected wide RAM INIT matrix"}
set cases {}
while {[gets $file row] >= 0} {
    lassign [split $row "\t"] case width init
    if {$case ni {ones held_out} || $width ni {64 128 256} ||
            ![regexp {^[0-9]+'h[0-9A-F]+$} $init] || [dict exists $cases $case $width]} {
        error "Invalid bank INIT case $row"
    }
    dict set cases $case $width $init
}
close $file
set report [open actual.tsv w]
puts $report "cell\twidth"
set groups {}
foreach width {64 128 256} {
    set cells [get_cells -hierarchical -filter "NAME =~ bank_* && REF_NAME == RAM${width}X1S"]
    if {[llength $cells] == 0} {error "No RAM${width}X1S macros"}
    dict set groups $width $cells
    foreach cell [lsort $cells] {puts $report "$cell\t$width"}
}
close $report
dict for {case words} $cases {
    if {[dict size $words] != [dict size $groups]} {error "Missing INIT words in $case"}
    dict for {width cells} $groups {
        set_property INIT [dict get $words $width] $cells
    }
    write_bitstream "$case.bit"
}
