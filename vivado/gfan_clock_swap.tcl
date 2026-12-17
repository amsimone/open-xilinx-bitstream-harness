# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc ni {1 2} || ($argc == 2 && [lindex $argv 1] ne "clock") ||
        [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado, a routed Basys 3 clock bank and optional clock-pin mode"
}
set baseline [lindex $argv 0]
set clock_pins [expr {$argc == 2}]
set port [expr {$clock_pins ? "C" : "I0"}]
set label [expr {$clock_pins ? "selector" : "gfan"}]
set last_clock_wire [expr {$clock_pins ? 2 : 3}]
set mux_pattern {\.GCLK(_L)?_B([0-9]+)(_(EAST|WEST))?->>GFAN[01]$}
if {$clock_pins} {set mux_pattern {\.GCLK(_L)?_B([0-9]+)(_(EAST|WEST))?->>CLK(?:_L)?[01]$}}
file copy -force [info script] driver.tcl
open_checkpoint [file join $baseline baseline.dcp]
if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
set nets [get_nets -hierarchical]
set cells [get_cells -hierarchical -filter {IS_PRIMITIVE}]
set placement [list [get_property LOC $cells] [get_property BEL $cells]]
set original {}
foreach net $nets route [get_property ROUTE $nets] {dict set original $net $route}
proc snapshot {nets filename} {
    set out [open $filename w]
    foreach pip [lsort -unique [get_pips -of_objects $nets]] {puts $out $pip}
    close $out
}
snapshot $nets baseline-pips.txt
set table [open [file join $baseline clock-routes.tsv] r]
if {[gets $table] ne "net\tsink\ttile\t$label\tchannel\tswitch\troute"} {error "Unexpected clock route table"}
set banks {}
set tested {}
set targets [open [file join $baseline targets.tsv] w]
puts $targets "net\tmux\tsource_node\tsink_node\tsource\tsink\torientation\trow\tmux_pip"
while {[gets $table line] >= 0} {
    lassign [split $line \t] net sink tile gfan channel pip route
    if {[dict exists $banks $channel] || [dict exists $tested $net] ||
            ![regexp {INT_([LR])_X[0-9]+Y([0-9]+)} $tile -> side y] ||
            $route ne [dict get $original $net] || $pip ni [get_pips -of_objects [get_nets $net]]} {
        error "Invalid baseline route for channel $channel"
    }
    set pin [get_pins "$sink/$port"]
    if {[get_property NAME [get_nets -of_objects $pin]] ne $net} {error "Incorrect baseline sink on $net"}
    set path [lindex $route 0]
    set driver [get_pins -leaf -of_objects [get_nets $net] -filter {DIRECTION == OUT}]
    if {![regexp $mux_pattern $pip -> left leaf]} {
        error "Unexpected horizontal clock leaf for $net"
    }
    dict set banks $channel [list $net $sink $tile $gfan $pip $path $leaf]
    dict set tested $net 1
    puts $targets [join [list $net "$tile/$gfan" [lindex $path 0] [lindex $path end] \
        [file dirname $driver] $sink $side [expr {$y/50}] $pip] \t]
}
close $table
close $targets
if {[lsort -integer [dict keys $banks]] ne {0 1 2 3 4 5 6 7 8 9 10 11}} {error "Expected twelve baseline clock channels"}
dict for {channel row} $banks {
    lassign $row net sink
    set item [get_nets $net]
    reset_property IS_ROUTE_FIXED $item
    reset_property FIXED_ROUTE $item
    route_design -quiet -unroute -nets $item
    disconnect_net -net $item -objects [get_pins "$sink/$port"]
}
set selected [open selected.tsv w]
puts $selected "case\tnet\tmux\tbaseline_pip\tselected_pip"
set attempts [open attempts.tsv w]
puts $attempts "case\tnet\tmux\tresult"
dict for {channel row} $banks {
    lassign $row net sink tile gfan old path leaf
    set opposite [expr {$channel ^ 1}]
    lassign [dict get $banks $opposite] other_net other_sink dest_tile dest_gfan other_pip dest_path other_leaf
    regexp {INT_([LR])_} $dest_tile -> side
    set alias [lindex $path end-$last_clock_wire]
    if {![regexp {(GCLK(_L)?_B[0-9]+)(_(EAST|WEST))$} $alias -> clock_name]} {
        error "Unexpected clock route suffix $alias on $net"
    }
    set suffix [expr {$side eq "L" ? "WEST" : "EAST"}]
    set gclk [regsub {_(EAST|WEST)$} $alias "_$suffix"]
    if {$side eq "L"} {
        set input "GCLK_L_B${leaf}"
        if {$leaf >= 6} {append input _WEST}
    } else {
        set input "GCLK_B${leaf}"
        if {$leaf < 6} {append input _EAST}
    }
    set wanted "$dest_tile/INT_$side.$input->>$dest_gfan"
    set item [get_nets $net]
    connect_net -net $item -objects [get_pins "$other_sink/$port"]
    set new_route [concat [lrange $path 0 end-[expr {$last_clock_wire + 1}]] [list $gclk] \
        [lrange $dest_path end-[expr {$last_clock_wire - 1}] end]]
    set_property FIXED_ROUTE $new_route $item
    set_property IS_ROUTE_FIXED TRUE $item
    set actual [get_pips -of_objects $item]
    if {$wanted ni $actual || $old in $actual} {error "The swapped route on $net did not use $wanted"}
    puts $selected [join [list round-01 $net "$tile/$gfan" $old $wanted] \t]
    puts $attempts [join [list round-01 $net "$tile/$gfan" selected] \t]
}
close $selected
close $attempts
foreach net $nets route [get_property ROUTE $nets] {
    if {![dict exists $tested $net] && $route ne [dict get $original $net]} {
        error "Untargeted route changed on $net"
    }
}
if {$placement ne [list [get_property LOC $cells] [get_property BEL $cells]]} {error "Placement changed"}
report_route_status -file round-01-route.rpt
set file [open round-01-route.rpt]
set status [read $file]
close $file
if {![regexp {# of nets with routing errors[. ]*:\s*0(\s|$)} $status]} {error "The clock routes have errors"}
snapshot $nets round-01-pips.txt
write_checkpoint round-01.dcp
