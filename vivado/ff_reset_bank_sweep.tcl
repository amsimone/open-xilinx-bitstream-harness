# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 2 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {
    error "Expected Vivado 2026.2 build 6713330, a bank directory and a reset plan"
}
lassign $argv bank plan
open_checkpoint [file join $bank bank.dcp]
if {[get_property PART [current_design]] ne [xc7_part]} {
    error "Expected a [xc7_part] checkpoint"
}

set placements {}
set source [open [file join $bank placements.tsv] r]
if {[gets $source] ne "cell\tsite\tbel\ttile\ttile_type\tslot"} {error "Bad placement header"}
while {[gets $source row] >= 0} {
    lassign [split $row "\t"] name site bel
    dict set placements $name "$site/$bel"
}
close $source
set cases {}
set source [open $plan r]
if {[gets $source] ne "case\tset_cell"} {error "Bad reset plan header"}
while {[gets $source row] >= 0} {
    lassign [split $row "\t"] case name
    if {![dict exists $placements $name]} {error "Unknown FF $name"}
    dict set cases $case $name FDSE
}
close $source

set nets [get_nets -hierarchical]
set names [get_property NAME $nets]
set baseline_routes [get_property ROUTE $nets]
set controls {}
set paths {}
set bindings {}
foreach name $names net $nets route $baseline_routes {
    dict set paths $name [lsort [get_pips -of_objects $net]]
    dict set controls $name $route
    foreach pin [get_pins -quiet -of_objects $net] {
        lassign [split $pin /] instance port
        if {[dict exists $placements $instance]} {
            dict lappend bindings $instance [list $port $name]
        }
    }
}

set results [open results.tsv w]
puts $results "case\tset_cells\telapsed_s"
set state {}
foreach {case targets} $cases {
    set started [clock seconds]
    set replacements {}
    foreach name [dict keys $state] {
        if {![dict exists $targets $name]} {dict lappend replacements FDRE $name}
    }
    foreach name [dict keys $targets] {
        if {![dict exists $state $name]} {dict lappend replacements FDSE $name}
    }
    set reconnect {}
    set change_names {}
    set locations {}
    foreach {primitive cells} $replacements {
        foreach name $cells {
            lappend change_names $name
            lappend locations $name [dict get $placements $name]
            foreach binding [dict get $bindings $name] {
                lassign $binding pin net
                if {$pin eq "R" && $primitive eq "FDSE"} {set pin S}
                dict lappend reconnect $net "$name/$pin"
            }
        }
    }
    if {[llength $change_names]} {
        set affected [get_nets [dict keys $reconnect]]
        reset_property IS_ROUTE_FIXED $affected
        reset_property FIXED_ROUTE $affected
        route_design -unroute -nets $affected
        set removed [get_cells $change_names]
        set_property DONT_TOUCH FALSE $removed
        remove_cell $removed
        foreach {primitive cells} $replacements {
            create_cell -reference $primitive $cells
        }
        set_property INIT "1'b0" [get_cells $change_names]
        foreach {net pins} $reconnect {
            connect_net -net [get_nets $net] -objects [get_pins $pins]
        }
        place_cell $locations
        foreach name [dict keys $reconnect] {
            set route [dict get $controls $name]
            if {[llength $route] == 1 && [llength [lindex $route 0]] >= 2} {
                set net [get_nets $name]
                set_property FIXED_ROUTE [lindex $route 0] $net
                set_property IS_ROUTE_FIXED TRUE $net
            }
        }
        route_design
    }
    if {[lsort $names] ne [lsort [get_property NAME [get_nets -hierarchical]]]} {
        error "Logical nets changed in $case"
    }
    foreach name $names {
        if {[lsort [get_pips -of_objects [get_nets $name]]] ne [dict get $paths $name]} {
            error "Physical PIPs for $name changed in $case"
        }
    }
    set cells [get_cells [dict keys $placements]]
    foreach name [get_property NAME $cells] site [get_property LOC $cells] bel [get_property BEL $cells] \
            primitive [get_property REF_NAME $cells] init [get_property INIT $cells] {
        set expected [expr {[dict exists $targets $name] ? "FDSE" : "FDRE"}]
        if {"$site/[lindex [split $bel .] end]" ne [dict get $placements $name] ||
                $primitive ne $expected || $init ne "1'b0"} {
            error "Unexpected placement or settings for $name in $case"
        }
    }
    report_route_status -file "$case-route.rpt"
    write_bitstream "$case.bit"
    puts $results "$case\t[dict size $targets]\t[expr {[clock seconds] - $started}]"
    flush $results
    set state $targets
}
close $results
