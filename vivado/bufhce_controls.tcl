if {$argc != 2 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, harness root and BUFHCE site"
}
lassign $argv root site
if {$site ni {BUFHCE_X1Y0 BUFHCE_X1Y12}} {error "Unexpected BUFHCE site"}
set argv [list probe-native.v "$root/vivado/basys3.xdc" bufhce_controls BUFHCE $site]
set argc [llength $argv]
source "$root/vivado/hardblock_probe.tcl"
set buffer [get_cells regional_buffer]
set cells [lsort [get_cells -hierarchical]]
set nets [lsort [get_nets -hierarchical]]
set baseline [list [get_property LOC $cells] [get_property BEL $cells] [get_property ROUTE $nets]]
set controls [open controls.tsv r]
set results [open settings.tsv w]
puts $results "case\tsettings"
set defaults [dict create IS_CE_INVERTED 0 CE_TYPE SYNC INIT_OUT 0]
while {[gets $controls row] != -1} {
    lassign [split $row \t] name options
    set expected [dict merge $defaults $options]
    dict for {property value} $expected {
        set_property $property $value $buffer
        set actual [get_property $property $buffer]
        if {$property eq "CE_TYPE"} {
            if {$actual ne $value} {error "Unexpected enable mode"}
        } elseif {$actual ni [list $value "1'b$value"]} {error "Unexpected $property"}
    }
    if {[list [get_property LOC $cells] [get_property BEL $cells] [get_property ROUTE $nets]] ne $baseline} {
        error "The BUFHCE setting changed placement or routing"
    }
    write_bitstream "$name.bit"
    puts $results "$name\t$options"
    flush $results
}
close $controls
close $results
