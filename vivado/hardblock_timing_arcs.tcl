if {$argc != 2 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Unexpected Vivado or scope"}
foreach checkpoint $argv directory {dsp ram} reference {DSP48E1 RAMB36E1} {
    open_checkpoint $checkpoint
    if {[get_property PART [current_design]] ne "xc7a35tcpg236-1"} {error "Unexpected part"}
    set cells [get_cells -hierarchical -filter "REF_NAME == $reference"]
    if {[llength $cells] == 0} {error "No $reference in the selected checkpoint"}
    set properties [open "$directory/native-cells.tsv" w]
    puts $properties "cell\tsite\tref\tregistered_fields"
    foreach cell [lsort -dictionary $cells] {
        if {$reference eq "DSP48E1"} {
            set keys {AREG ACASCREG A_INPUT BREG BCASCREG B_INPUT ADREG DREG MREG PREG USE_DPORT USE_MULT USE_PATTERN_DETECT}
        } else {
            set keys {DOA_REG DOB_REG RAM_MODE READ_WIDTH_A READ_WIDTH_B WRITE_WIDTH_A WRITE_WIDTH_B}
        }
        set effective {}
        foreach key $keys {lappend effective "$key=[get_property $key $cell]"}
        puts $properties [join [list $cell [get_property LOC $cell] $reference [join $effective ","]] "\t"]
    }
    close $properties
    report_route_status -file "$directory/native-route-status.rpt"
    write_sdf -mode sta -process_corner slow "$directory/native-slow.sdf"
    write_sdf -mode sta -process_corner fast "$directory/native-fast.sdf"
    close_design
}
