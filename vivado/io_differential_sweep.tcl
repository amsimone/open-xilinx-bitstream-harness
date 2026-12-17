# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 3 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {
    error "Expected Vivado 2026.2 build 6713330 and positive, negative, and output package pins"
}
lassign $argv positive negative output
read_verilog [file join [file dirname [info script]] io_differential_probe.v]
synth_design -top differential_probe -part [xc7_part]
set_property -dict [list PACKAGE_PIN $positive IOSTANDARD LVDS_25] [get_ports p]
set_property -dict [list PACKAGE_PIN $negative IOSTANDARD LVDS_25] [get_ports n]
set_property -dict [list PACKAGE_PIN $output IOSTANDARD LVCMOS33] [get_ports led]
set design [current_design]
set_property CFGBVS VCCO $design
set_property CONFIG_VOLTAGE 3.3 $design
set_property BITSTREAM.GENERAL.COMPRESS FALSE $design
set_property BITSTREAM.GENERAL.CRC DISABLE $design
set_property BITSTREAM.SEU.ESSENTIALBITS NO $design
opt_design
place_design
route_design
report_route_status -file route-status.rpt
write_checkpoint differential.dcp

set cells [get_cells -hierarchical]
set layout [get_property LOC $cells]
set nets [get_nets -hierarchical]
set routes [get_property ROUTE $nets]
set inputs [get_ports {p n}]
set port [get_ports p]
set log [open settings.tsv w]
puts $log "case\tpositive_pin\tnegative_pin\toutput_pin\tstandard\ttermination\tlow_power"
foreach {case term low} {
    baseline 0 1
    termination 1 1
    full_power 0 0
    held_out 1 0
} {
    set_property DIFF_TERM $term $port
    set_property IBUF_LOW_PWR $low $port
    if {[get_property IOSTANDARD $inputs] ne {LVDS_25 LVDS_25} ||
            [get_property DIFF_TERM $port] != $term || [get_property IBUF_LOW_PWR $port] != $low ||
            [get_property LOC $cells] ne $layout || [get_property ROUTE $nets] ne $routes} {
        error "Unexpected differential settings, placement, or routes in $case"
    }
    write_bitstream "$case.bit"
    puts $log [join [list $case [get_property PACKAGE_PIN $port] \
        [get_property PACKAGE_PIN [get_ports n]] [get_property PACKAGE_PIN [get_ports led]] \
        LVDS_25 $term $low] "\t"]
    flush $log
}
close $log
