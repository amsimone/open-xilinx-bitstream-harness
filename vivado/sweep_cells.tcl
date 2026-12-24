# Write one bitstream per case from a routed checkpoint: <checkpoint> <cases> <output folder>.
# Each line of <cases> is "case cell property value [cell property value ...]". Every case starts from the original settings.
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
lassign $argv checkpoint cases out
open_checkpoint $checkpoint
set_property SEVERITY {Warning} [get_drc_checks {PDRC-* AVAL-* REQP-*}]
file mkdir $out
set file [open $cases]
foreach line [split [string trim [read $file]] \n] {
    set undo {}
    foreach {cell property value} [lrange $line 1 end] {
        lappend undo $cell $property [get_property $property [get_cells $cell]]
        set_property $property $value [get_cells $cell]
    }
    write_bitstream -force $out/[lindex $line 0].bit
    foreach {cell property value} $undo {set_property $property $value [get_cells $cell]}
}
close $file
