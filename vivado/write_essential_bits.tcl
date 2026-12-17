# Export Vivado's essential-bit metadata for an existing routed reference.
# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 1} {
    error "Expected a routed Basys 3 checkpoint"
}
open_checkpoint [lindex $argv 0]
if {[get_property PART [current_design]] ne [xc7_part]} {
    error "Expected a Basys 3 checkpoint"
}
set_property BITSTREAM.SEU.ESSENTIALBITS YES [current_design]
write_bitstream -bin_file essential.bit
