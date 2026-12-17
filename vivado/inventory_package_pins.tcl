# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 1 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Unexpected Vivado"}
open_checkpoint [lindex $argv 0]
if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
set pins [get_package_pins]
set report [open package-pins.tsv w]
puts $report "pin\tfunction\tsite\tsite_type\ttiles"
foreach pin $pins {
    set func [get_property PIN_FUNC $pin]
    set site [get_sites -quiet -of_objects $pin]
    set types {}
    set tiles {}
    if {[llength $site]} {
        set types [get_property SITE_TYPE $site]
        set tiles [get_tiles -quiet -of_objects $site]
    }
    puts $report [join [list $pin $func $site $types $tiles] \t]
}
close $report
