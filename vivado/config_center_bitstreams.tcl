if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
foreach case {base icap32 icap16 icap8 dna combined} {
    open_checkpoint "$case.dcp"
    if {[get_property PART [current_design]] ne "xc7a35tcpg236-1"} {error "Unexpected part"}
    write_bitstream "$case.bit"
    close_design
}
