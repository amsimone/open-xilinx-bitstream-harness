# Implement one design of vivado/verify_upstream_update.py and write its cases.
# perf <column 0> <region> <feedback>: route each MMCM output through the channels listed in cases.tsv.
# refclk <odiv0> <odiv1> | xadc <live>: one placed and routed design per case.
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
lassign $argv family first second
set part xc7a35tcpg236-1
set here [file dirname [file normalize [info script]]]
read_verilog $here/upstream_update_probe.v
read_xdc $here/basys3.xdc
switch $family {
    perf {
        lassign [list $first $second] region feedback
        synth_design -top perf_probe -part $part -generic FEEDBACK=$feedback
        set_property LOC MMCME2_ADV_X0Y$region [get_cells clocks]
        set_property CLOCK_DEDICATED_ROUTE FALSE [get_nets -of_objects [get_pins system_buffer/O]]
        set count [expr {$feedback ? 1 : 4}]
        for {set i 0} {$i < $count} {incr i} {
            set_property LOC BUFR_X0Y[expr {4 * $region + $i}] [get_cells "loads\[$i\].buffer"]
        }
    }
    refclk {
        synth_design -top refclk_probe -part $part -generic ODIV0=$first -generic ODIV1=$second
        foreach {port pin} {ref0_p B8 ref0_n A8 ref1_p B10 ref1_n A10} {set_property PACKAGE_PIN $pin [get_ports $port]}
        create_clock -period 10 -name ref0 [get_ports ref0_p]
        create_clock -period 10 -name ref1 [get_ports ref1_p]
    }
    xadc {synth_design -top xadc_probe -part $part -generic LIVE=$first}
    default {error "Unknown family $family"}
}
set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property BITSTREAM.GENERAL.COMPRESS FALSE [current_design]
set_property BITSTREAM.GENERAL.CRC DISABLE [current_design]
opt_design
place_design
route_design

proc finish {name} {
    report_route_status -file $name-route.rpt
    set out [open $name-pips.tsv w]
    foreach net [lsort [get_nets -hierarchical]] {
        foreach pip [lsort [get_pips -quiet -of_objects $net]] {puts $out "$net\t$pip"}
    }
    close $out
    write_checkpoint -force $name.dcp
    write_bitstream -force $name.bit
}
if {$family ne "perf"} {finish reference; return}

# Replace the performance channel, its regional mux and the I/O clock nodes; keep everything else fixed.
set y [expr {52 * $region}]
set cmt CMT_TOP_R_LOWER_B_X8Y[expr {9 + $y}]
set hclk HCLK_CMT_X8Y[expr {26 + $y}]
set ioi HCLK_IOI3_X1Y[expr {26 + $y}]
set sources [expr {$feedback ? {CLKFBOUT} : {CLKOUT0 CLKOUT1 CLKOUT2 CLKOUT3}}]
proc nodes {cmt hclk ioi channel mux} {
    set result {}
    foreach wire [list $cmt/CMT_R_LOWER_B_CLK_PERF$channel $hclk/HCLK_CMT_MUX_PHSR_PERFCLK$mux \
                       $ioi/HCLK_IOI_IO_PLL_CLK${mux}_DMUX $ioi/HCLK_IOI_RCLK$mux] {
        set node [get_nodes -of_objects [get_wires $wire]]
        if {[llength $node] != 1} {error "No single node for $wire"}
        lappend result $node
    }
    return $result
}
set moved {}
foreach source $sources {
    set net [get_nets -of_objects [get_pins clocks/$source]]
    set channel {}; set mux {}
    foreach pip [get_pips -of_objects $net] {
        regexp "MMCM_${source}->>CMT_R_LOWER_B_CLK_PERF(\[0-3\])$" $pip -> channel
        regexp {HCLK_CMT_MUX_PHSR_PERFCLK([0-3])$} $pip -> mux
    }
    if {$channel eq {} || $mux eq {}} {error "$source has no performance route: [get_pips -of_objects $net]"}
    lappend moved $net
    set native($source) [get_property ROUTE $net]
    set before($source) [nodes $cmt $hclk $ioi $channel $mux]
    puts "NATIVE $source channel $channel mux $mux"
}
set cells [lsort [get_cells -hierarchical -filter {IS_PRIMITIVE}]]
set layout [list [get_property LOC $cells] [get_property BEL $cells]]
set others {}
foreach net [lsort [get_nets -hierarchical]] {if {$net ni $moved} {lappend others $net}}
set stable [get_property ROUTE $others]
set input [open cases.tsv]
foreach line [split [string trim [read $input]] \n] {
    set assignment [lassign $line case]
    reset_property IS_ROUTE_FIXED $moved
    reset_property FIXED_ROUTE $moved
    route_design -unroute -nets $moved
    foreach source $sources net $moved {channel mux} $assignment {
        set map {}
        foreach old $before($source) new [nodes $cmt $hclk $ioi $channel $mux] {lappend map $old $new}
        set route {}
        foreach token [split [string map {\{ " \{ " \} " \} "} $native($source)] " "] {
            if {[dict exists $map $token]} {set token [dict get $map $token]}
            append route $token " "
        }
        set_property FIXED_ROUTE $route $net
        set_property IS_ROUTE_FIXED TRUE $net
    }
    route_design -nets $moved
    if {[get_property ROUTE $others] ne $stable || [list [get_property LOC $cells] [get_property BEL $cells]] ne $layout} {
        error "Placement or unrelated routes changed in $case"
    }
    finish $case
}
close $input
