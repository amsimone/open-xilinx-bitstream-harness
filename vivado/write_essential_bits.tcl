# Export Vivado's essential-bit metadata for an existing routed reference.
if {$argc != 1} {
    error "Expected a routed Basys 3 checkpoint"
}
open_checkpoint [lindex $argv 0]
if {[get_property PART [current_design]] ne "xc7a35tcpg236-1"} {
    error "Expected a Basys 3 checkpoint"
}
set_property BITSTREAM.SEU.ESSENTIALBITS YES [current_design]
write_bitstream -bin_file essential.bit
