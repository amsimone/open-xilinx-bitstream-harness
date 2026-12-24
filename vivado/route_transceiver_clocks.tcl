# Route every clock that leaves a transceiver quad over each of the 14 clock lines to its BUFG: <checkpoint> <output folder>.
# Case n moves clock i to line (i + n) mod 14. The start is a design of generate_transceiver_clock_design.py.
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
lassign $argv checkpoint out
open_checkpoint $checkpoint
set nets {}
foreach pin [lsort [get_pins -of_objects [get_cells -hierarchical -filter {REF_NAME == BUFG || REF_NAME == BUFGCTRL}] -filter {DIRECTION == IN && IS_CONNECTED}]] {
    set net [get_nets -of_objects $pin]
    set driver [get_pins -leaf -of_objects $net -filter {DIRECTION == OUT}]
    if {[regexp {GTPE2|IBUFDS_GTE2} [get_property REF_NAME [get_cells -of_objects $driver]]]} {lappend nets $net}
}
puts "CLOCKS [llength $nets] $nets"
set common [get_tiles -of_objects [get_sites -of_objects [get_cells -hierarchical -filter {REF_NAME == GTPE2_COMMON}]]]
for {set case 0} {$case < 14} {incr case} {
    route_design -unroute -nets $nets
    set i 0
    foreach net $nets {
        set line [get_nodes -of_objects [get_wires $common/HCLK_GTP_CK_IN[expr {($i + $case) % 14}]]]
        set from [get_nodes -of_objects [get_site_pins -of_objects $net -filter {DIRECTION == OUT}]]
        set to [get_nodes -of_objects [get_site_pins -of_objects $net -filter {DIRECTION == IN}]]
        incr i
        if {[catch {
            set first [find_routing_path -quiet -from $from -to $line]
            set second [find_routing_path -quiet -from $line -to $to]
            if {![llength $first] || ![llength $second]} {error "no path"}
            set_property FIXED_ROUTE [concat $first [lrange $second 1 end]] $net
        } message]} {puts "SKIP case $case $net $line: $message"}
    }
    route_design
    set folder $out/case-$case
    file mkdir $folder
    file copy -force [file dirname $checkpoint]/reference-cells.tsv $folder
    set file [open $folder/reference-pips.tsv w]
    foreach net [lsort [get_nets -hierarchical]] {foreach pip [lsort [get_pips -quiet -of_objects $net]] {puts $file "$net\t$pip"}}
    close $file
    if {[catch {write_bitstream -force $folder/reference.bit} message]} {puts "FAILED case $case: $message"}
    foreach net $nets {catch {set_property IS_ROUTE_FIXED 0 $net}}
}
