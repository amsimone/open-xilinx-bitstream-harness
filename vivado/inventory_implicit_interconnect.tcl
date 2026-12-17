# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 1 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected the pinned Vivado and a routed Basys 3 checkpoint"
}
open_checkpoint [lindex $argv 0]
if {[get_property PART [current_design]] ne [xc7_part]} {error "Wrong part"}
set table [open choices.tsv r]
set report [open topology.tsv w]
puts $report "tile\tsource\tdestination\tupstream\tnative_pips\tsame_node\tproperties"
while {[gets $table line] >= 0} {
    lassign [split $line \t] tile source finish state
    set from [get_wires -quiet $tile/$source]
    set to [get_wires -quiet $tile/$finish]
    if {[llength $from] != 1 || [llength $to] != 1} {error "Missing $tile/$source or $tile/$finish"}
    set a [get_nodes -quiet -of_objects $from]
    set b [get_nodes -quiet -of_objects $to]
    set native {}
    foreach pip [get_pips -quiet -of_objects $from] {
        if {[string match "*.$source->>$finish" $pip] ||
            [string match "*.$source<<->>$finish" $pip] || [string match "*.$finish<<->>$source" $pip]} {
            lappend native $pip
        }
    }
    set detail {}
    if {[llength $native] == 1} {
        set prop [list_property $native]
        foreach name {IS_PSEUDO IS_FIXED IS_BUFFERED IS_DIRECTIONAL PIP_TYPE} {
            if {$name in $prop} {lappend detail "$name=[get_property $name $native]"}
        }
    }
    puts $report [join [list $tile $source $finish $state $native [expr {$a ne {} && $a eq $b}] $detail] \t]
}
close $table
close $report
