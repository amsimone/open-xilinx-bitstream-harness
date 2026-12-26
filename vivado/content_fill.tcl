# Build a design of generate_content_fill.py in the current folder: <part>
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Unexpected Vivado"}
read_verilog probe.v
synth_design -top content_fill -part [lindex $argv 0] -flatten_hierarchy none
set_property SEVERITY {Warning} [get_drc_checks]
set file [open place.tsv]; set text [read $file]; close $file
set pairs {}
foreach line [split [string trim $text] "\n"] {lappend pairs {*}[split $line "\t"]}
place_cell $pairs
place_design
route_design
report_route_status -file reference-route.rpt
set out [open reference-cells.tsv w]
foreach cell [get_cells -filter IS_PRIMITIVE] {if {[get_property LOC $cell] ne ""} {puts $out "$cell\t[get_property REF_NAME $cell]\t[get_property LOC $cell]\t[get_property BEL $cell]"}}
close $out
set out [open reference-pips.tsv w]
foreach net [get_nets -hierarchical -top_net_of_hierarchical_group -segments] {foreach pip [get_pips -quiet -of_objects $net] {puts $out "$net\t$pip"}}
close $out
write_bitstream -force reference.bit
