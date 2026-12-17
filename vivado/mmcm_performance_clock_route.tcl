# Establish the Basys 3 MMCM and regional buffer control in one right-hand region.
# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
lassign $argv source pins region profile
if {$region eq {}} {set region 0}
if {$region ni {0 1}} {error "Expected region index 0 or 1"}
if {$profile eq {}} {set profile all}
set active [dict get {all {0 1 2 3} none {} first {0 1} second {2 3} feedback {0}} $profile]
read_verilog $source
read_xdc $pins
synth_design -top mmcm_controls -part [xc7_part]
for {set index 0} {$index < 4} {incr index} {
    set name [format {outputs[%d].regional.buffer} $index]
    set buffer [get_cells -hier -filter "NAME == \"$name\""]
    if {$index ni $active} {
        if {[llength $buffer]} {error "Unexpected regional buffer $name"}
        continue
    }
    if {[llength $buffer] != 1 || [get_property REF_NAME $buffer] ne "BUFR"} {error "Missing deliberate regional buffer $name"}
    set_property LOC BUFR_X1Y[expr {$index + 4 * $region}] $buffer
    set net [get_nets -of_objects [get_pins $buffer/O]]
    set sinks [get_pins -of_objects $net -filter {DIRECTION == IN}]
    set load [get_cells -of_objects $sinks -filter {REF_NAME == FDRE}]
    if {[llength $load] != 1} {error "Missing unique register clocked by $name: $sinks"}
    set_property LOC SLICE_X[expr {$index + 44}]Y[expr {4 + 50 * $region}] $load
}
set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property BITSTREAM.GENERAL.COMPRESS FALSE [current_design]
set_property BITSTREAM.GENERAL.CRC DISABLE [current_design]
opt_design
place_design
route_design
report_route_status -file route-status.rpt
set manifest [open performance-paths.tsv w]
puts $manifest "buffer\tlocation\tinput_driver\tpip"
foreach buffer [lsort [get_cells -hier -filter {REF_NAME == BUFR}]] {
    set net [get_nets -of_objects [get_pins $buffer/I]]
    set src [get_pins -of_objects $net -filter {DIRECTION == OUT}]
    foreach pip [lsort [get_pips -of_objects $net]] {
        puts $manifest [join [list $buffer [get_property LOC $buffer] $src $pip] "\t"]
    }
}
close $manifest
write_checkpoint perf-clock.dcp
