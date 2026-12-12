if {$argc != 1 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado and the Basys 3 XDC"
}
lassign $argv xdc
set argv [list cascade.v $xdc slicem_srl_cascade]
set argc [llength $argv]
source [file join [file dirname [info script]] hardblock_probe.tcl]

set file [open sites.txt r]
set site_names [split [string trim [read $file]] "\n"]
close $file
set sites [get_sites -quiet $site_names]
if {[llength $sites] != [llength $site_names]} {error "A requested SLICEM site is absent"}
set paths [get_site_pips -of_objects $sites -filter {NAME =~ *DI1MUX* && IS_USED}]
set out [open site-pips.txt w]
foreach path [lsort $paths] {puts $out $path}
close $out

set cells [get_cells -hierarchical -filter {NAME =~ srl_* && REF_NAME == SRLC32E}]
set out [open actual.tsv w]
puts $out "cell\tsite\tbel"
foreach cell $cells site [get_property LOC $cells] bel [get_property BEL $cells] {
    puts $out "$cell\t$site\t$bel"
}
close $out

if {[file exists cases.tsv]} {
    set file [open cases.tsv r]
    if {[gets $file] ne "case\tbel\tinit"} {error "Unexpected SRL cascade INIT matrix"}
    set cases {}
    while {[gets $file row] >= 0} {
        lassign [split $row "\t"] case bel init
        if {$case ni {ones held_out} || $bel ni {A B C D} ||
                ![regexp {^32'h[0-9A-F]{8}$} $init] || [dict exists $cases $case $bel]} {
            error "Unexpected SRL cascade INIT row $row"
        }
        dict set cases $case $bel $init
    }
    close $file
    set groups {}
    foreach bel {A B C D} {
        set group [get_cells -hierarchical -filter "NAME =~ srl_${bel}_* && REF_NAME == SRLC32E"]
        if {[llength $group] != [llength $sites]} {error "Unexpected SRL footprint at BEL $bel"}
        dict set groups $bel $group
    }
    dict for {case words} $cases {
        if {[dict size $words] != [dict size $groups]} {error "Missing INIT words in $case"}
        dict for {bel group} $groups {
            set_property INIT [dict get $words $bel] $group
        }
        write_bitstream "$case.bit"
    }
}
