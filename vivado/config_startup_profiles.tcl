# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 1 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado and a routed checkpoint"}
set checkpoint [lindex $argv 0]
set matrix [open cases.tsv]
while {[gets $matrix line] >= 0} {
    lassign [split $line \t] name
    if {![regexp {^[a-z0-9_]+$} $name]} {error "Invalid name"}
    open_checkpoint $checkpoint
    if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
    set specifications [lrange [split $line \t] 1 end]
    if {[llength $specifications] % 2} {error "Expected options and their values"}
    foreach {property value} $specifications {
        if {![string match "BITSTREAM.STARTUP.*" $property]} {error "Unexpected property $property"}
        set_property $property $value [current_design]
        if {![string equal -nocase $value [get_property $property [current_design]]]} {error "Vivado changed $property"}
    }
    write_bitstream "$name.bit"
    if {$name eq "mixed"} {
        set_property BITSTREAM.GENERAL.CRC ENABLE [current_design]
        write_bitstream "$name-crc.bit"
    }
    close_design
}
close $matrix
