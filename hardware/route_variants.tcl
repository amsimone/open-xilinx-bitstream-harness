# Propose random routes for the nets loop[*] of ring_oscillators.py and write Vivado's delay of each:
# <checkpoint> <output folder> <variants> <seed> <variants to write as bitstreams>
# routes.tsv: variant, oscillator, slow max, slow min, fast max, fast min (ps), nodes, pips. Variant -1 is the original route.
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
lassign $argv checkpoint out variants seed bitstreams
file mkdir $out
open_checkpoint $checkpoint
expr {srand($seed)}
set count [llength [get_nets loop[*]]]
set table [open $out/routes.tsv w]
proc record {table variant i net} {
    set delay [get_net_delays -of_objects $net]
    set pips [get_pips -of_objects $net]
    puts $table [join [list $variant $i [get_property SLOW_MAX $delay] [get_property SLOW_MIN $delay] [get_property FAST_MAX $delay] [get_property FAST_MIN $delay] [get_nodes -of_objects $net] $pips] "\t"]
}
for {set i 0} {$i < $count} {incr i} {record $table -1 $i [get_nets loop[$i]]}
for {set i 0} {$i < $count} {incr i} {
    set net [get_nets loop[$i]]
    # The route starts at the interconnect wire that the output drives, so that the slice itself stays as it is.
    set pin($i) [get_nodes -of_objects [get_site_pins -of_objects $net -filter {DIRECTION == OUT}]]
    set from($i) [get_nodes -of_objects $net -filter {NAME =~ */*LOGIC_OUTS*}]
    set to($i) [get_nodes -of_objects [get_site_pins -of_objects $net -filter {DIRECTION == IN}]]
    set tile [get_tiles -of_objects [get_sites -of_objects [get_cells nand_$i]]]
    set place($i) [list [get_property INT_TILE_X $tile] [get_property INT_TILE_Y $tile]]
}
set wires {NN2BEG NE2BEG NW2BEG SS2BEG SE2BEG SW2BEG EE2BEG WW2BEG NN6BEG NE6BEG NW6BEG SS6BEG SE6BEG SW6BEG EE4BEG WW4BEG NL1BEG NR1BEG SL1BEG SR1BEG EL1BEG ER1BEG WL1BEG WR1BEG}
set all [get_nets loop[*]]
for {set v 0} {$v < $variants} {incr v} {
    foreach net $all {set_property IS_ROUTE_FIXED 0 $net}
    route_design -unroute -nets $all
    set reach [lindex {2 5 9 14} [expr {$v % 4}]]
    set begun [clock milliseconds]
    for {set i 0} {$i < $count} {incr i} {
        set net [get_nets loop[$i]]
        for {set try 0} {$try < 12} {incr try} {
            lassign $place($i) x y
            set x [expr {$x + int(rand() * (2 * $reach + 1)) - $reach}]
            set y [expr {$y + int(rand() * (2 * $reach + 1)) - $reach}]
            set wire [lindex $wires [expr {int(rand() * [llength $wires])}]][expr {int(rand() * 4)}]
            set tile [get_tiles -quiet -filter "INT_TILE_X == $x && INT_TILE_Y == $y && (TYPE == INT_L || TYPE == INT_R)"]
            if {![llength $tile]} continue
            set middle [get_nodes -quiet -of_objects [get_wires -quiet $tile/$wire]]
            if {![llength $middle]} continue
            set first [find_routing_path -quiet -from $from($i) -to $middle]
            set second [find_routing_path -quiet -from $middle -to $to($i)]
            if {![llength $first] || ![llength $second]} continue
            set path [concat $pin($i) $first [lrange $second 1 end]]
            if {[llength [lsort -unique $path]] != [llength $path]} continue
            # find_routing_path also returns wires that are in use. The pin belongs to this net already.
            if {[llength [get_nets -quiet -of_objects [get_nodes [lrange $path 1 end-1]]]]} continue
            # A two-way switch does not tell its direction, so patch_routes.py cannot place it.
            if {[llength [get_pips -quiet -of_objects [get_nodes $path] -filter {!IS_DIRECTIONAL}]]} {
                set used [get_wires -quiet -of_objects [get_nodes $path] -filter {NAME =~ */LV* || NAME =~ */LH*}]
                if {[llength $used]} continue
            }
            if {[catch {set_property FIXED_ROUTE $path $net}]} continue
            break
        }
        if {[get_property ROUTE_STATUS $net] eq "ROUTED"} {record $table $v $i $net} else {puts "NONE $v $i [get_property ROUTE_STATUS $net]"}
    }
    puts "VARIANT $v [expr {[clock milliseconds] - $begun}] ms"
    flush $table
    if {$v < $bitstreams} {
        write_bitstream -force $out/variant-$v.bit
    }
}
close $table
