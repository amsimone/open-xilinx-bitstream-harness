# Export matched bitstream content and essential flags at both MMCM sites.
# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
if {$argc != 3} {error "Expected the absent reference and two clock sites"}
foreach name {absent lower upper} path $argv {
    open_checkpoint $path
    set design [current_design]
    if {[get_property PART $design] ne [xc7_part]} {error "Unexpected part"}
    set mmcm [get_cells -quiet -hierarchical -filter {REF_NAME == MMCME2_ADV}]
    if {[llength $mmcm] != ($name ne "absent")} {error "Unexpected MMCM cells in $name"}
    if {$name ne "absent" && [get_property LOC $mmcm] ne [dict get {lower MMCME2_ADV_X1Y0 upper MMCME2_ADV_X1Y1} $name]} {
        error "Unexpected MMCM location in $name"
    }
    set_property BITSTREAM.SEU.ESSENTIALBITS YES $design
    write_bitstream "$name.bit"
    close_design
}
