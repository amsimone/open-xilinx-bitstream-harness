# Apply the cases of hardblock_bit_code_matrix.py to a routed checkpoint and write one bitstream per case.
# Each case starts from the checkpoint's defaults. A setting Vivado rejects is logged in rejected.tsv and left at
# its default; that case's bitstream is still written, and the decoder drops the rejected bits for that case.
# Usage: vivado -mode batch -source hardblock_bit_code_sweep.tcl -tclargs <checkpoint> <settings.tsv>
if {$argc != 2 || [version -short] ne "2026.2"} {error "Expected pinned Vivado, a checkpoint and a settings table"}
lassign $argv checkpoint matrix
open_checkpoint $checkpoint
set_property SEVERITY {Warning} [get_drc_checks {NSTD-1 UCIO-1 REQP-49}]
set cells [get_cells -hierarchical]
set nets [get_nets -hierarchical]
set routes [get_property ROUTE $nets]
set placement [get_property LOC $cells]
set file [open $matrix r]
gets $file
set cases {}
set order {}
while {[gets $file row] >= 0} {
    lassign [split $row "\t"] case cell property value
    if {![dict exists $cases $case]} {lappend order $case}
    dict lappend cases $case [list $cell $property $value]
}
close $file
set defaults {}
foreach entry [dict get $cases base] {
    lassign $entry cell property value
    dict set defaults "$cell $property" $value
}
set rejected [open rejected.tsv w]
puts $rejected "case\tcell\tproperty\tvalue\tmessage"
foreach case $order {
    if {[file exists $case.bit]} {continue}
    dict for {key value} $defaults {
        lassign $key cell property
        set_property $property $value [get_cells $cell]
    }
    foreach entry [dict get $cases $case] {
        lassign $entry cell property value
        if {[catch {set_property $property $value [get_cells $cell]} message]} {
            puts $rejected [join [list $case $cell $property $value [string map {"\n" " "} $message]] "\t"]
            set_property $property [dict get $defaults "$cell $property"] [get_cells $cell]
        }
    }
    flush $rejected
    if {[get_property ROUTE $nets] ne $routes || [get_property LOC $cells] ne $placement} {
        # The setting changed placement or routing (a BRAM width, say); skip the case and reopen the checkpoint.
        puts $rejected [join [list $case - - - "placement or routes changed"] "\t"]
        flush $rejected
        close_design
        open_checkpoint $checkpoint
        set_property SEVERITY {Warning} [get_drc_checks {NSTD-1 UCIO-1 REQP-49}]
        set cells [get_cells -hierarchical]
        set nets [get_nets -hierarchical]
        set routes [get_property ROUTE $nets]
        set placement [get_property LOC $cells]
        continue
    }
    if {[catch {write_bitstream -force $case.bit} message]} {
        puts $rejected [join [list $case - - - [string map {"\n" " "} $message]] "\t"]
        flush $rejected
    }
}
close $rejected
