if {$argc != 2 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {
    error "Expected the pinned tool, implementation driver, and XDC"
}
lassign $argv driver xdc
set argv [list probe.v $xdc slicem_wemux_probe]
set argc [llength $argv]
source $driver
set sites [open sites.txt r]; set output [open actual.tsv w]
puts $output "site\tfrom_pin\tused"
while {[gets $sites site] >= 0} {
    foreach pip [get_site_pips -of_objects [get_sites $site] -filter {NAME =~ *WEMUX*}] {
        puts $output "$site\t[get_property FROM_PIN $pip]\t[get_property IS_USED $pip]"
    }
}
close $output; close $sites
