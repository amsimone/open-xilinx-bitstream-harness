# Implement one design of vivado/verify_upstream_clock_io.py and write its cases.
# bufmr <column> <source region> <target region> <BUFMR>: rows of cases.tsv are case, PHASER, channel, CLKINT, CE_TYPE, INIT_OUT, inverted CE.
# ccio <part> <column> <region>: both MRCC pads of the region's bank through both BUFMRs, on Vivado's own routes.
# output: every general I/O pin as an OBUF; cases.tsv has one standard and slew per pin.
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
set family [lindex $argv 0]
set part [expr {$family eq "ccio" ? [lindex $argv 1] : "xc7a35tcpg236-1"}]
set here [file dirname [file normalize [info script]]]
read_verilog $here/upstream_clock_io_probe.v
proc finish {name {full 1}} {
    report_route_status -file $name-route.rpt
    if {$full} {
        set out [open $name-pips.tsv w]
        foreach net [lsort [get_nets -hierarchical]] {
            foreach pip [lsort [get_pips -quiet -of_objects $net]] {puts $out "$net\t$pip"}
        }
        close $out
    }
    write_bitstream -force $name.bit
}
proc settings {voltage bank} {
    set_property CFGBVS $bank [current_design]
    set_property CONFIG_VOLTAGE $voltage [current_design]
    set_property BITSTREAM.GENERAL.COMPRESS FALSE [current_design]
    set_property BITSTREAM.GENERAL.CRC DISABLE [current_design]
}
proc table {} {
    set input [open cases.tsv]
    set rows [split [string trim [read $input]] \n]
    close $input
    return $rows
}
if {$family eq "output"} {
    create_project -in_memory -part $part
    set_property design_mode PinPlanning [current_fileset]
    open_io_design -name pins
    set pins {}
    foreach pin [lsort [get_package_pins -filter {IS_GENERAL_PURPOSE}]] {
        set site [get_sites -quiet -of_objects $pin]
        if {[llength $site] == 1 && [string match IOB_X* $site]} {lappend pins $pin $site}
    }
    close_project
    read_verilog $here/upstream_clock_io_probe.v
    set count [expr {[llength $pins] / 2}]
    synth_design -top output_probe -part $part -generic COUNT=$count
    set out [open pins.tsv w]
    set index 0
    foreach {pin site} $pins {
        set_property -dict "PACKAGE_PIN $pin IOSTANDARD LVCMOS18" [get_ports pad\[$index\]]
        puts $out "$index\t$pin\t$site\t[get_tiles -of_objects $site]"
        incr index
    }
    close $out
    settings 1.8 GND
    opt_design; place_design; route_design
    write_checkpoint -force reference.dcp
    set routes [get_property ROUTE [get_nets -hierarchical]]
    finish base
    foreach row [table] {
        set case [lindex $row 0]
        for {set i 0} {$i < $count} {incr i} {
            # Uniform cases name one setting; mixed cases give a list that repeats over the pins.
            set choice [lindex $row [expr {1 + $i % ([llength $row] - 1)}]]
            lassign [split $choice /] standard slew
            set_property -dict "IOSTANDARD $standard SLEW $slew" [get_ports pad\[$i\]]
        }
        if {[get_property ROUTE [get_nets -hierarchical]] ne $routes} {error "Routes changed in $case"}
        finish $case 0
    }
    return
}
if {$family eq "ccio"} {
    lassign $argv - - column region
    synth_design -top ccio_probe -part $part
    set clock_region X${column}Y$region
    set pads {}
    foreach pin [lsort [get_package_pins -filter {PIN_FUNC =~ *_MRCC_* && PIN_FUNC =~ IO_L*P_*}]] {
        set site [get_sites -quiet -of_objects $pin]
        if {[llength $site] == 1 && [get_clock_regions -of_objects $site] eq $clock_region} {lappend pads $pin}
    }
    if {[llength $pads] != 2} {error "Expected two MRCC pads in $clock_region, got $pads"}
    # L12 feeds BUFMR 0 through CCIO0 or BUFMR 1 through CCIO3; try the legal order.
    set sites {}
    foreach i {0 1} {
        set_property LOC BUFMRCE_X${column}Y[expr {2 * $region + $i}] [get_cells "path\[$i\].multi_buffer"]
        set_property LOC BUFR_X${column}Y[expr {4 * $region + $i}] [get_cells "path\[$i\].region"]
    }
    if {[llength [glob -nocomplain swap]]} {set pads [lreverse $pads]}
    foreach i {0 1} {set_property PACKAGE_PIN [lindex $pads $i] [get_ports pad\[$i\]]}
    set_property IOSTANDARD LVCMOS33 [get_ports]
    settings 3.3 VCCO
    set_property SEVERITY Warning [get_drc_checks UCIO-1]
    opt_design; place_design; route_design
    write_checkpoint -force reference.dcp
    finish reference
    return
}

lassign $argv - column from to index
read_xdc $here/basys3.xdc
synth_design -top bufmr_probe -part $part
set_property LOC BUFMRCE_X${column}Y[expr {2 * $from + $index}] [get_cells multi_buffer]
set_property LOC BUFR_X${column}Y[expr {4 * $to}] [get_cells region]
set_property CLOCK_DEDICATED_ROUTE FALSE [get_nets -of_objects [get_pins multi_buffer/I]]
settings 3.3 VCCO
opt_design; place_design; route_design
write_checkpoint -force reference.dcp
set side [expr {$column ? "L" : "R"}]
set x [expr {$column ? 106 : 8}]
set ioi_x [expr {$column ? 113 : 1}]
proc node {wire} {
    set node [get_nodes -quiet -of_objects [get_wires -quiet $wire]]
    if {[llength $node] != 1} {error "No single node for $wire"}
    return $node
}
set source HCLK_CMT[expr {$column ? "_L" : ""}]_X${x}Y[expr {26 + 52 * $from}]
set target HCLK_CMT[expr {$column ? "_L" : ""}]_X${x}Y[expr {26 + 52 * $to}]
set ioi HCLK_IOI3_X${ioi_x}Y[expr {26 + 52 * $to}]
set lower CMT_TOP_${side}_LOWER_T_X${x}Y[expr {18 + 52 * $to}]
set upper CMT_TOP_${side}_UPPER_B_X${x}Y[expr {31 + 52 * $to}]
set clock [get_nets -of_objects [get_pins multi_buffer/O]]
set data [get_nets -of_objects [get_pins multi_buffer/I]]
set tail [lindex [split [string trim [get_property ROUTE $clock] "{} "] " "] end]
set cells [lsort [get_cells -hierarchical -filter {IS_PRIMITIVE}]]
set layout [list [get_property LOC $cells] [get_property BEL $cells]]
set others {}
foreach net [lsort [get_nets -hierarchical]] {if {$net ni [list $clock $data]} {lappend others $net}}
set stable [get_property ROUTE $others]
set driver [get_nodes -of_objects [get_site_pins -of_objects [get_pins source_reg/Q]]]
proc fix {net route} {
    reset_property IS_ROUTE_FIXED $net
    reset_property FIXED_ROUTE $net
    route_design -unroute -nets $net
    set_property FIXED_ROUTE $route $net
    set_property IS_ROUTE_FIXED TRUE $net
}
# The two fabric inputs of the source region's BUFMRs come up through the lower PHASER tile.
route_design -unroute -nets $data
foreach k {0 1} {
    set feed [node $source/HCLK_CMT_MUX_CLKINT_$k]
    set input($k) [find_routing_path -from $driver -to $feed]
    if {[llength $input($k)] < 2} {error "No path to CLKINT $k"}
    lappend input($k) [node $source/HCLK_CMT_BUFMR_INP$index]
}
foreach row [table] {
    lassign $row case phaser channel clkint type initial inverted
    set position [string first $phaser ABCD]
    set tile [expr {$position < 2 ? $lower : $upper}]
    set reference [expr {$position < 2 ? "CMT_PHASERREF_DOWN_PHASERIN_$phaser" : "CMT_PHASERREF_PHASERIN_$phaser"}]
    set block [lindex {CA DB CA DB} $position]
    fix $clock [list [node $source/HCLK_CMT_BUFMRCE_O$index] [node $source/HCLK_CMT_BUFMR_PHASEREF$index] \
        [node $tile/$reference] [node $tile/CMT_PHASER_IN_${block}_PHASEREFCLK] [node $tile/CMT_PHASER_IN_${block}_RCLK] \
        [node $target/HCLK_CMT_PHASERIN_RCLK$position] [node $target/HCLK_CMT_MUX_PHSR_PERFCLK$channel] \
        [node $ioi/HCLK_IOI_IO_PLL_CLK${channel}_DMUX] [node $ioi/HCLK_IOI_RCLK$channel] $tail]
    fix $data $input($clkint)
    set_property CE_TYPE $type [get_cells multi_buffer]
    set_property INIT_OUT $initial [get_cells multi_buffer]
    set_property IS_CE_INVERTED $inverted [get_cells multi_buffer]
    route_design -nets [list $clock $data]
    if {[get_property ROUTE $others] ne $stable || [list [get_property LOC $cells] [get_property BEL $cells]] ne $layout} {
        error "Placement or unrelated routes changed in $case"
    }
    finish $case
}
