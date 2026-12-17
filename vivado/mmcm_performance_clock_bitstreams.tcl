# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Unexpected Vivado release"}
if {$argc == 0} {set argv {base lo hi combined}}
foreach profile $argv {
    if {$profile ni {base lo hi combined open rotated remaining_a remaining_b 0 1 2 3}} {error "Unexpected route profile $profile"}
    open_checkpoint $profile.dcp
    if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
    write_bitstream "$profile.bit"
    close_design
}
