# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
read_verilog probe.v
synth_design -top sstl_probe -part [xc7_part]
set_property -dict {PACKAGE_PIN V16 IOSTANDARD SSTL15} [get_ports data0]
set_property -dict {PACKAGE_PIN V17 IOSTANDARD SSTL15} [get_ports data1]
set_property -dict {PACKAGE_PIN V3 IOSTANDARD LVCMOS33} [get_ports led]
set_property INTERNAL_VREF 0.750 [get_iobanks 14]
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
write_checkpoint sstl.dcp
set cells [get_cells -hierarchical]
set locs [get_property LOC $cells]
set nets [get_nets -hierarchical]
set routes [get_property ROUTE $nets]
set ports [list [get_ports data0] [get_ports data1]]
set file [open settings.tsv w]
puts $file "case\tV16\tV17\tbank14_vref"
foreach {case a b} {
    baseline NONE NONE
    left40 UNTUNED_SPLIT_40 NONE
    left50 UNTUNED_SPLIT_50 NONE
    left60 UNTUNED_SPLIT_60 NONE
    right60 NONE UNTUNED_SPLIT_60
    held_out UNTUNED_SPLIT_40 UNTUNED_SPLIT_60
} {
    foreach port $ports term [list $a $b] {set_property IN_TERM $term $port}
    if {[get_property IN_TERM [lindex $ports 0]] ne $a || [get_property IN_TERM [lindex $ports 1]] ne $b ||
            [get_property LOC $cells] ne $locs || [get_property ROUTE $nets] ne $routes} {
        error "Unexpected settings or physical design for $case"
    }
    write_bitstream "$case.bit"
    puts $file "$case\t$a\t$b\t[get_property INTERNAL_VREF [get_iobanks 14]]"
    flush $file
}
close $file
