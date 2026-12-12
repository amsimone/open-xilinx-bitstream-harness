open_checkpoint [lindex $argv 0]
set tile HCLK_CMT_L_X106Y26
set sources {HCLK_CMT_CCIO0 HCLK_CMT_MUX_CLK_MMCM0 HCLK_CMT_MUX_CLK_PLL0 HCLK_CMT_MUX_CLK_MMCM13 HCLK_CMT_MUX_CLK_PLL7}
for {set i 4} {$i <= 13} {incr i} {lappend sources HCLK_CMT_MUX_CLK_$i}
set log [open upstream.tsv w]
puts $log "source\tnode\twires\tsite_pins\tincoming_pips\tdriving_site_pins"
foreach source $sources {
    set wire [get_wires -quiet "$tile/$source"]
    if {[llength $wire] != 1} {error "Expected one source wire for $source"}
    set node [get_nodes -of_objects $wire]
    set pips {}
    if {[llength $node]} {
        foreach member [get_wires -of_objects $node] {
            lappend pips {*}[get_pips -uphill -quiet -of_objects [get_wires $member]]
        }
    }
    set pips [lsort -unique $pips]
    set parents {}
    foreach pip $pips {
        foreach parent [get_nodes -uphill -quiet -of_objects $pip] {
            lappend parents {*}[get_site_pins -quiet -of_objects [get_nodes $parent]]
        }
    }
    puts $log "$source\t$node\t[join [get_wires -of_objects $node] {;}]\t[join [get_site_pins -quiet -of_objects $node] {;}]\t[join $pips {;}]\t[join [lsort -unique $parents] {;}]"
}
close $log
set lib [open library.tsv w]
puts $lib "primitive\tlogical_pins"
foreach name {MMCME2_ADV PLLE2_ADV} {
    set source [get_lib_cells -quiet */$name]
    if {[llength $source] == 0} {set source [get_lib_cells $name]}
    puts $lib "$name\t[join [get_lib_pins -of_objects $source] {;}]"
}
close $lib
