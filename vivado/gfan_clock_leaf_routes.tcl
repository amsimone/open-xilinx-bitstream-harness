# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc ni {1 2} || ($argc == 2 && [lindex $argv 1] ne "clock") ||
        [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, a routed clock bank and optional clock-pin mode"
}
set baseline [lindex $argv 0]
set channels {0 1 4 9}
set cases {round-01 {0 10 1 11 4 4 9 4} round-02 {0 11 1 10}}
set last_clock_wire 3
set mux_pattern {\.GCLK(_L)?_B([0-9]+)(_(EAST|WEST))?->>GFAN[01]$}
if {$argc == 2} {
    set channels {0 1}
    set cases {round-01 {0 6 1 7} round-02 {0 7 1 6}}
    set last_clock_wire 2
    set mux_pattern {\.GCLK(_L)?_B([0-9]+)(_(EAST|WEST))?->>CLK(?:_L)?[01]$}
}
file copy -force [info script] driver.tcl
set table [open [file join $baseline clock-routes.tsv] r]
gets $table
set targets {}
while {[gets $table line] >= 0} {
    lassign [split $line \t] net sink tile gfan channel pip route
    if {$channel ni $channels} {continue}
    if {![regexp $mux_pattern $pip -> side leaf]} {
        error "Unexpected source leaf for $net"
    }
    dict set targets $channel [list $net $sink $tile $gfan $pip $leaf $route]
}
close $table
if {[lsort -integer [dict keys $targets]] ne $channels} {error "Missing clock-leaf target"}
set data [open [file join [file dirname [pwd]] targets.tsv] w]
puts $data "net\tmux\tsource_node\tsink_node\tsource\tsink\torientation\trow\tmux_pip"
dict for {channel row} $targets {
    lassign $row net sink tile gfan old leaf route
    regexp {INT_([LR])_X[0-9]+Y([0-9]+)} $tile -> side y
    set path [lindex $route 0]
    puts $data [join [list $net "$tile/$gfan" [lindex $path 0] [lindex $path end] "buffer_[format %02d $channel]" \
        $sink $side [expr {$y/50}] $old] \t]
}
close $data
proc snapshot {all path} {
    set file [open $path w]
    foreach pip [lsort -unique [get_pips -of_objects $all]] {puts $file $pip}
    close $file
}
set selections [open selected.tsv w]
puts $selections "case\tnet\tmux\tbaseline_pip\tselected_pip"
set attempts [open attempts.tsv w]
puts $attempts "case\tnet\tmux\tresult"
foreach {case settings} $cases {
    open_checkpoint [file join $baseline baseline.dcp]
    if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
    set nets [get_nets -hierarchical]
    set cells [get_cells -hierarchical -filter {IS_PRIMITIVE}]
    set placement [list [get_property LOC $cells] [get_property BEL $cells]]
    set original {}
    foreach net $nets route [get_property ROUTE $nets] {dict set original $net $route}
    if {$case eq "round-01"} {snapshot $nets baseline-pips.txt}
    set changed {}
    dict for {channel row} $targets {
        lassign $row net sink tile gfan old leaf route
        if {![dict exists $settings $channel]} {
            puts $attempts [join [list $case $net "$tile/$gfan" no-alternate] \t]
            continue
        }
        set wanted [dict get $settings $channel]
        regexp {INT_([LR])_} $tile -> side
        if {$side eq "L"} {
            set wire "GCLK_L_B$wanted"
            if {$wanted>=6} {append wire _WEST}
        } else {
            set wire "GCLK_B$wanted"
            if {$wanted<6} {append wire _EAST}
        }
        set selected "$tile/INT_$side.$wire->>$gfan"
        set old_route [lindex $route 0]
        set before_branch end-[expr {$last_clock_wire + 1}]
        set at_branch end-$last_clock_wire
        set hclk [lindex $old_route $before_branch]
        set gclk [lindex $old_route $at_branch]
        if {($leaf<6)!=($wanted<6) ||
                ![regexp {HCLK_LEAF_CLK_B_(TOP|BOT)L?[0-9]+$} $hclk] ||
                ![regexp {(GCLK(_L)?_B)([0-9]+)(_(EAST|WEST))$} $gclk -> stem west number suffix] ||
                $number!=$leaf || $route ne [dict get $original $net]} {
            error "Unexpected original clock leaf geometry for $net"
        }
        set leaf_index [expr {$wanted<6 ? $wanted : $wanted-6}]
        set new_hclk [regsub {[0-9]+$} $hclk $leaf_index]
        set new_gclk [string map [list "$stem$leaf$suffix" "$stem$wanted$suffix"] $gclk]
        set item [get_nets $net]
        reset_property IS_ROUTE_FIXED $item
        reset_property FIXED_ROUTE $item
        route_design -quiet -unroute -nets $item
        set_property FIXED_ROUTE [lreplace $old_route $before_branch $at_branch $new_hclk $new_gclk] $item
        set_property IS_ROUTE_FIXED TRUE $item
        if {$selected ni [get_pips -of_objects $item] || $old in [get_pips -of_objects $item]} {
            error "Required leaf switch is missing on $net"
        }
        dict set changed $net $selected
        puts $selections [join [list $case $net "$tile/$gfan" $old $selected] \t]
        puts $attempts [join [list $case $net "$tile/$gfan" selected] \t]
    }
    foreach net $nets route [get_property ROUTE $nets] {
        if {![dict exists $changed $net] && $route ne [dict get $original $net]} {error "Unrelated route changed on $net"}
    }
    if {$placement ne [list [get_property LOC $cells] [get_property BEL $cells]]} {error "Placement changed"}
    report_route_status -file "$case-route.rpt"
    set file [open "$case-route.rpt"]
    set report [read $file]
    close $file
    if {![regexp {# of nets with routing errors[. ]*:\s*0(\s|$)} $report]} {error "The clock leaf routes have errors"}
    snapshot $nets "$case-pips.txt"
    write_checkpoint "$case.dcp"
    close_design
}
close $selections
close $attempts
