if {$argc ni {2 3} || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado and the Basys 3 inputs"}
lassign $argv driver xdc extra_mux
if {$extra_mux eq {}} {set extra_mux A5FFMUX}
if {$extra_mux ni {A5FFMUX DFFMUX}} {error "Unexpected additional mux family"}
set argv [list probe.v $xdc slicem_mc31_output]
set argc [llength $argv]
source $driver
set plan [open sites.txt r]
set output [open site-pips.txt w]
while {[gets $plan site] >= 0} {
    set pips [get_site_pips -of_objects [get_sites $site] -filter +        [format {IS_USED && (NAME =~ *DOUTMUX* || NAME =~ *%s*)} $extra_mux]]
    foreach pip [lsort $pips] {puts $output $pip}
}
close $output; close $plan
