# Write the bitstream and the switches of design.dcp in the current folder, from SaturateRouting.java. Never load it into a device.
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
open_checkpoint design.dcp
set_property SEVERITY {Warning} [get_drc_checks]
set out [open reference-pips.tsv w]
foreach net [get_nets -hierarchical -top_net_of_hierarchical_group -segments] {foreach pip [get_pips -quiet -of_objects $net] {puts $out "$net\t$pip"}}
close $out
write_bitstream -force reference.bit
