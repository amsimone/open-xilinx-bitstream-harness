# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Unexpected Vivado version"}
open_checkpoint reference.dcp
if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected target part"}
set rx [lsort -dictionary [get_cells -hierarchical -filter {REF_NAME == ISERDESE2}]]
if {[llength $rx] != 2} {error "Expected captures for both pads"}
set loc [get_property LOC $rx]
set nets [get_nets -hierarchical]
set routes [get_property ROUTE $nets]
set baseline {
    INIT_Q1 0 INIT_Q2 0 INIT_Q3 0 INIT_Q4 0
    SRVAL_Q1 0 SRVAL_Q2 0 SRVAL_Q3 0 SRVAL_Q4 0
    NUM_CE 2 DYN_CLK_INV_EN FALSE DYN_CLKDIV_INV_EN FALSE
}
set log [open cases.tsv w]
puts $log "case\tattribute\tsite\toutcome"
foreach {name changes site} {
    baseline {} both
    init_q1 {INIT_Q1 1} both
    init_q2 {INIT_Q2 1} both
    init_q3 {INIT_Q3 1} both
    init_q4 {INIT_Q4 1} both
    srval_q1 {SRVAL_Q1 1} both
    srval_q2 {SRVAL_Q2 1} both
    srval_q3 {SRVAL_Q3 1} both
    srval_q4 {SRVAL_Q4 1} both
    num_ce {NUM_CE 1} both
    dyn_clk {DYN_CLK_INV_EN TRUE} both
    dyn_clkdiv {DYN_CLKDIV_INV_EN TRUE} both
    held_v17 {INIT_Q1 1 INIT_Q4 1 SRVAL_Q2 1 SRVAL_Q3 1 NUM_CE 1 DYN_CLK_INV_EN TRUE} ILOGIC_X0Y11
    held_v16 {INIT_Q2 1 INIT_Q3 1 SRVAL_Q1 1 SRVAL_Q4 1 DYN_CLKDIV_INV_EN TRUE} ILOGIC_X0Y12
} {
    set expected [dict merge $baseline $changes]
    set target $rx
    if {$site ne "both"} {
        set target [get_cells -hierarchical -filter "REF_NAME == ISERDESE2 && LOC == $site"]
        if {[llength $target] != 1} {error "Expected a single capture at $site"}
    }
    set_property -dict $baseline $rx
    set_property -dict $expected $target
    dict for {property value} $expected {
        foreach actual [get_property $property $target] {
            if {[regsub {^1'b} $actual {}] ne $value} {
                error "Unexpected property $property in $name: $actual versus $value"
            }
        }
    }
    if {[get_property LOC $rx] ne $loc || [get_property ROUTE $nets] ne $routes} {
        error "Physical design changed in $name"
    }
    if {[catch {write_bitstream "$name.bit"} message]} {
        puts "Rejected $name: $message"
        set result rejected
    } else {
        set result generated
    }
    puts $log [join [list $name $changes [get_property LOC $target] $result] "\t"]
    flush $log
}
close $log
