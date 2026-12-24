# Write the resistance and capacitance that Vivado uses for every wire, and the delays of every switch, one tile per type:
# -tclargs <part> <output.tsv>
lassign $argv part output
link_design -part $part -top x
foreach model [get_speed_models] { catch { set by([get_property SPEED_INDEX $model]) $model } }
set out [open $output w]
foreach model [array names by] {
    set line "M\t$model\t$by($model)"
    foreach name [list_property $by($model)] { append line "\t$name=[get_property $name $by($model)]" }
    puts $out $line
}
foreach tile [get_tiles] {
    set type [get_property TILE_TYPE $tile]
    if {[info exists done($type)]} { continue }
    set done($type) 1
    foreach wire [get_wires -quiet -of_objects $tile] { puts $out "W\t$type\t[lindex [split $wire /] 1]\t[get_property SPEED_INDEX $wire]" }
    foreach pip [get_pips -quiet -of_objects $tile] { puts $out "P\t$type\t[lindex [split $pip /] 1]\t[get_property SPEED_INDEX $pip]" }
}
close $out
