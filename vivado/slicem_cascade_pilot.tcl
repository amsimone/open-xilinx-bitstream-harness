if {$argc != 2 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, the implementation driver and the Basys 3 XDC"
}
lassign $argv driver xdc
set argv [list cascade.v $xdc slicem_srl_cascade]
set argc [llength $argv]
source $driver
set sites [open sites.txt r]
set out [open site-pips.tsv w]
puts $out "site\tpip\tfrom_pin\tis_used"
while {[gets $sites site] >= 0} {
    foreach pip [get_site_pips -of_objects [get_sites $site] -filter {NAME =~ *DI1MUX*}] {
        puts $out "$site\t$pip\t[get_property FROM_PIN $pip]\t[get_property IS_USED $pip]"
    }
}
close $out; close $sites
