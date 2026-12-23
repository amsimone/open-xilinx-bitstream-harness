# Write one bitstream per line of a case file from a routed checkpoint: <checkpoint> <cases.tsv> <shard> <shards>.
# A case line is: name <tab> property=value <tab> property=value ... Properties return to their initial values between cases.
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
lassign $argv checkpoint cases shard shards
open_checkpoint $checkpoint
set design [current_design]
set file [open $cases]; set lines [split [string trim [read $file]] "\n"]; close $file
set report [open report-$shard.tsv w]
for {set i $shard} {$i < [llength $lines]} {incr i $shards} {
    set fields [split [lindex $lines $i] "\t"]
    set name [lindex $fields 0]
    set changed {}
    set problem ""
    foreach field [lrange $fields 1 end] {
        set at [string first = $field]
        set property [string range $field 0 $at-1]
        lappend changed $property [get_property $property $design]
        if {[catch {set_property $property [string range $field $at+1 end] $design} message]} {set problem $message}
    }
    if {$problem eq "" && [catch {write_bitstream -force $name.bit} message]} {set problem $message}
    puts $report "$name\t[expr {$problem eq "" ? "ok" : [string map {"\n" " " "\t" " "} $problem]}]"; flush $report
    foreach {value property} [lreverse $changed] {
        if {$value eq ""} {reset_property -quiet $property $design} else {set_property $property $value $design}
    }
}
close $report
