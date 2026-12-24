# Route the reference clock of every IDELAYCTRL through each of the 12 leaf clocks of its row: <checkpoint> <output folder>.
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
lassign $argv checkpoint out
open_checkpoint $checkpoint
set net [get_nets reference]
set route [get_property ROUTE $net]
puts "ROUTE $route"
foreach half {TOP BOT} {
    foreach index {0 1 2 3 4 5} {
        set folder $out/leaf-$half$index
        file mkdir $folder
        set_property ROUTE [regsub -all {HCLK_IOI_LEAF_GCLK_(TOP|BOT)\d} $route HCLK_IOI_LEAF_GCLK_$half$index] $net
        puts "LEAF $half$index [get_property ROUTE_STATUS $net]"
        set file [open $folder/reference-pips.tsv w]
        foreach other [lsort [get_nets -hierarchical]] {foreach pip [lsort [get_pips -quiet -of_objects $other]] {puts $file "$other\t$pip"}}
        close $file
        write_bitstream -force $folder/reference.bit
    }
}
