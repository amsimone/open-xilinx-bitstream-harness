if {$argc != 2 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado and storage pilot inputs"
}
lassign $argv checkpoint placements
open_checkpoint $checkpoint
set f [open $placements r]
gets $f
set sites {}
while {[gets $f row] >= 0} {
    lassign [split $row "\t"] cell site bel ref
    dict set sites $site $ref
}
close $f
set output [open wemux-site-pips.tsv w]
puts $output "site\tprimitive\tsite_pip\tproperties"
dict for {site ref} $sites {
    foreach pip [get_site_pips -of_objects [get_sites $site] -filter {NAME =~ *WEMUX*}] {
        set properties {}
        foreach name [list_property $pip] {
            dict set properties $name [get_property $name $pip]
        }
        puts $output "$site\t$ref\t$pip\t$properties"
    }
}
close $output
