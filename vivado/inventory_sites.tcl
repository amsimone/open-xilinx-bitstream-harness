# Export the package-specific site and placement restrictions from Vivado.
if {$argc != 1} {
    error "Expected a checkpoint for the part to inventory"
}
open_checkpoint [lindex $argv 0]
set part [get_property PART [current_design]]
set sites [lsort -dictionary [get_sites]]
set types [get_property SITE_TYPE $sites]
set restricted [get_property PROHIBIT $sites]
set report [open vivado-sites.tsv w]
puts $report "site\tsite_type\tprohibit"
foreach name $sites type $types prohibit $restricted {
    puts $report "$name\t$type\t$prohibit"
}
close $report
set metadata [open vivado-site-inventory.tsv w]
puts $metadata "part\t$part"
puts $metadata "version\t[version -short]"
puts $metadata "site_count\t[llength $sites]"
close $metadata
