# Route chosen pips of a routed design: <checkpoint> <rows> <output folder> <cases> <seed> [tiles].
# Each line of <rows> is "tile_type destination source". Every case unroutes the design and grows, from the drivers of its
# nets, trees of free nodes that end in pips not seen before. The trees need not reach a load, so the bitstreams are only
# good for comparing pips with bits. For each pip it tries the given number of random tiles, 3 without it. Several runs can share the
# output folder. Vivado reports the pips of case n in case-<seed>-n/reference-pips.tsv.
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
lassign $argv checkpoint rows out cases seed tries
if {$tries eq ""} {set tries 3}
open_checkpoint $checkpoint
expr {srand($seed)}
set_property SEVERITY {Warning} [get_drc_checks]
proc shuffle {list} {
    set keyed {}
    foreach item $list {lappend keyed [list [expr {rand()}] $item]}
    return [lmap pair [lsort -real -index 0 $keyed] {lindex $pair 1}]
}
proc uphill {node} {
    global up
    if {![info exists up($node)]} {
        set up($node) {}
        # A node has the name of one of its wires, and finding the wire is far quicker than finding the node.
        foreach source [get_nodes -quiet -uphill -of_objects [get_nodes -of_objects [get_wires $node]]] {
            if {"$source" ne $node} {lappend up($node) "$source"}
        }
    }
    return $up($node)
}
proc tree {node} {
    global children
    set text " $node"
    if {![info exists children($node)]} {return $text}
    foreach child [lrange $children($node) 1 end] {append text " \{[tree $child] \}"}
    return $text[tree [lindex $children($node) 0]]
}
proc strike {pip} {
    global todo
    if {![regexp {^(.*)_X\d+Y\d+/[^.]*\.(.*?)(?:<<)?->>?(.*)$} $pip - type from to] || ![info exists todo($type\ $to\ $from)]} {return 0}
    unset todo($type\ $to\ $from)
    return 1
}
# Vivado does not write a phaser without its reference clocks, so the nets at its other pins keep their routes.
array set taken {}
set kept [get_nets -quiet -top_net_of_hierarchical_group -segments -of_objects [get_pins -quiet -of_objects [get_cells -quiet -hierarchical -filter {REF_NAME =~ PHASER* || REF_NAME == PHY_CONTROL}] -filter {REF_PIN_NAME != RCLK && IS_CONNECTED}]]
foreach node [get_nodes -quiet -of_objects $kept] {set taken($node) 1}
set others {}
foreach net [get_nets -hierarchical -top_net_of_hierarchical_group -filter {TYPE != POWER && TYPE != GROUND}] {if {[lsearch -exact $kept $net] < 0} {lappend others $net}}
proc unroute {} {
    global kept others
    if {[llength $kept]} {route_design -unroute -nets [get_nets $others]} else {route_design -unroute}
}
unroute
foreach net [get_nets -hierarchical -top_net_of_hierarchical_group -filter {TYPE != POWER && TYPE != GROUND && ROUTE_STATUS != INTRASITE}] {
    set pin [get_site_pins -quiet -of_objects $net -filter {DIRECTION == OUT}]
    if {[llength $pin] == 1 && [lsearch -exact $kept $net] < 0} {set drivers([get_property NAME [get_nodes -of_objects $pin]]) $net}
}
puts "FORCE drivers [array size drivers]"
set file [open $rows]
foreach line [split [string trim [read $file]] \n] {set todo($line) 1}
close $file
foreach line [array names todo] {
    lassign $line type to from
    if {![info exists tiles($type)]} {set tiles($type) [get_tiles -quiet -filter "TYPE == $type"]}
}
for {set case 0} {$case < $cases && [array size todo]} {incr case} {
    # Leave out what other runs with the same output folder have covered.
    foreach path [glob -nocomplain $out/case-*/reference-pips.tsv] {
        if {[info exists read($path)]} continue
        set read($path) 1
        set file [open $path]
        foreach line [split [read $file] \n] {strike [lindex [split $line \t] 1]}
        close $file
    }
    array unset owner; array unset children
    foreach node [array names drivers] {set owner($node) $node}
    set planned 0
    foreach line [shuffle [array names todo]] {
        lassign $line type to from
        foreach tile [lrange [shuffle $tiles($type)] 0 [expr {$tries - 1}]] {
            if {![info exists ends($tile/$to)]} {
                foreach wire [list $tile/$to $tile/$from] {
                    set node [get_nodes -quiet -of_objects [get_wires -quiet $wire]]
                    set ends($wire) [expr {[llength $node] == 1 ? [get_property NAME $node] : ""}]
                }
            }
            if {![info exists ends($tile/$from)]} {
                set node [get_nodes -quiet -of_objects [get_wires -quiet $tile/$from]]
                set ends($tile/$from) [expr {[llength $node] == 1 ? [get_property NAME $node] : ""}]
            }
            set last $ends($tile/$to); set first $ends($tile/$from)
            if {$last eq "" || $first eq "" || [info exists owner($last)] || [info exists taken($last)] || [info exists taken($first)] || [info exists dead($first)]} continue
            # Search backwards from the source of the pip to the trees grown so far.
            array unset next
            set next($first) {}
            set queue [list $first]; set root ""
            for {set i 0} {$i < [llength $queue] && $i < 2500} {incr i} {
                set node [lindex $queue $i]
                if {[info exists owner($node)]} {set root $node; break}
                foreach above [shuffle [uphill $node]] {
                    if {$above ne $last && ![info exists taken($above)] && ![info exists next($above)]} {set next($above) $node; lappend queue $above}
                }
            }
            if {$root eq ""} {set dead($first) 1; continue}
            set node $root
            while {$node ne $last} {
                set below [expr {$node eq $first ? $last : $next($node)}]
                lappend children($node) $below
                set owner($below) $owner($root)
                set node $below
            }
            incr planned
            break
        }
    }
    if {!$planned} break
    set nets {}; set refused 0
    foreach node [array names drivers] {
        if {![info exists children($node)]} continue
        if {[catch {set_property FIXED_ROUTE " \{[tree $node] \}" [get_nets $drivers($node)]} message]} {
            incr refused; puts "FORCE refused $drivers($node): [string range $message 0 200]"
        } else {lappend nets $drivers($node)}
    }
    set folder $out/case-$seed-$case
    file mkdir $folder
    set file [open $folder/reference-pips.tsv w]; set seen 0
    foreach net $nets {
        foreach pip [lsort [get_pips -quiet -of_objects [get_nets $net]]] {
            puts $file "$net\t$pip"
            incr seen [strike $pip]
        }
    }
    # Unrouting everything but the phaser nets leaves the constants routed too.
    foreach net [expr {[llength $kept] ? [concat $kept [get_nets -hierarchical -filter {TYPE == POWER || TYPE == GROUND}]] : {}}] {foreach pip [lsort [get_pips -quiet -of_objects [get_nets $net]]] {puts $file "$net\t$pip"}}
    close $file
    set read($folder/reference-pips.tsv) 1
    write_bitstream -force $folder/reference.bit
    flush stdout; puts "FORCE case $case planned $planned nets [llength $nets] refused $refused new $seen left [array size todo]"
    foreach net $nets {set_property IS_ROUTE_FIXED 0 [get_nets $net]}
    unroute
    if {!$seen} break
}
