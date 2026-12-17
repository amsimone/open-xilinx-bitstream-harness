# Resolve Vivado's bidirectional PIP names using the directed routed node trees.
# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 2 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, a baseline checkpoint, and a directory of routed cases"
}
lassign $argv baseline run
file copy -force [info script] [file join $run normalize-driver.tcl]

proc node_edges {tree aliases edges_name} {
    upvar 1 $edges_name edges
    set previous {}
    set branches {}
    foreach token [regexp -all -inline {[{}]|[^{}\s]+} $tree] {
        if {$token eq "\{"} {
            lappend branches $previous
        } elseif {$token eq "\}"} {
            set previous [lindex $branches end]
            set branches [lrange $branches 0 end-1]
        } else {
            regsub {^<[0-9]+>} $token {} token
            if {[dict exists $aliases $token]} {set token [dict get $aliases $token]}
            if {$previous ne {}} {dict set edges $previous $token 1}
            set previous $token
        }
    }
}

proc normalize_snapshot {checkpoint snapshot} {
    set input [open $snapshot r]
    set recorded [lsort -unique [split [string trim [read $input]] "\n"]]
    close $input
    open_checkpoint $checkpoint
    if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
    set nets [get_nets -hierarchical]
    if {[lsort -unique [get_pips -of_objects $nets]] ne $recorded} {
        error "Routed checkpoint PIPs differ from $snapshot"
    }
    set endpoints {}
    set aliases {}
    foreach pip $recorded {
        if {![regexp {^([^/]+)/([^.]+)\.(.+?)<<->>(.+)$} $pip -> tile type left right]} {continue}
        set nodes {}
        foreach wire [list $left $right] {
            set node [get_nodes -of_objects [get_wires "$tile/$wire"]]
            if {[llength $node] != 1} {error "Cannot resolve node at $tile/$wire"}
            foreach alias [get_wires -of_objects $node] {dict set aliases $alias $node}
            lappend nodes $node
        }
        dict set endpoints $pip $nodes
    }
    set edges {}
    foreach route [get_property ROUTE $nets] {node_edges $route $aliases edges}
    set canonical {}
    foreach pip $recorded {
        if {![regexp {^([^/]+)/([^.]+)\.(.+?)<<->>(.+)$} $pip -> tile type left right]} {
            lappend canonical $pip
            continue
        }
        lassign [dict get $endpoints $pip] first second
        set forward [dict exists $edges $first $second]
        set reverse [dict exists $edges $second $first]
        if {$forward == $reverse} {error "Cannot establish a unique routed direction for $pip ($first, $second)"}
        if {$forward} {
            lappend canonical "$tile/$type.$left->>$right"
        } else {
            lappend canonical "$tile/$type.$right->>$left"
        }
    }
    set output [open "[file rootname $snapshot].directed.txt" w]
    foreach pip [lsort -unique $canonical] {puts $output $pip}
    close $output
    close_design
}

normalize_snapshot $baseline [file join $run baseline-pips.txt]
foreach dcp [lsort [glob -directory $run round-*.dcp]] {
    normalize_snapshot $dcp "[file rootname $dcp]-pips.txt"
}
