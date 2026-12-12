if {$argc != 0 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado in a run directory with recorded IMUX predictions"
}
if {![file isfile predictions.json]} {error "Missing pre-recorded IMUX frame predictions"}
set input [open cases.txt r]
while {[gets $input label] >= 0} {
    if {![regexp {^round-[0-9]+$} $label]} {error "Unexpected IMUX case $label"}
    open_checkpoint "$label.dcp"
    set design [current_design]
    if {[get_property PART $design] ne "xc7a35tcpg236-1" ||
            [get_property BITSTREAM.GENERAL.COMPRESS $design] ||
            ![string equal -nocase [get_property BITSTREAM.GENERAL.CRC $design] "Disable"]} {
        error "Unexpected part or bitstream options for $label"
    }
    write_bitstream "$label.bit"
    close_design
}
close $input
