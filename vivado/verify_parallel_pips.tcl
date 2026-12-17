# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 2 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {error "Expected the pinned Vivado, original DCP and replacement table"}
lassign $argv original edit_file
set stream [open $edit_file r]
if {[gets $stream] ne "net\toriginal\treplacement"} {error "Unexpected replacement table"}
set changes {}
while {[gets $stream line] >= 0} {
    lassign [split $line "\t"] net old new
    if {$old eq {} || $new eq {}} {error "Incomplete replacement in $line"}
    dict lappend changes $net [list $old $new]
}
close $stream
if {![dict size $changes]} {error "No PIP replacements to verify"}

proc device_pip_name {wanted} {
    if {![regexp {^([^/]+)/([^.]+)\.(.+?)((<<)?->>)(.+)$} $wanted -> tile kind source arrow reverse sink]} {
        error "Unexpected RapidWright PIP name $wanted"
    }
    set possible [list "$tile/$kind.$source->>$sink" "$tile/$kind.$source<<->>$sink" "$tile/$kind.$sink<<->>$source"]
    set found [get_pips -quiet $possible]
    if {[llength $found] != 1} {error "Cannot resolve unique Vivado PIP for $wanted ($found)"}
    return [get_property NAME $found]
}

set baseline {}
set expected {}
foreach {case checkpoint} [list original $original control control.dcp updated updated.dcp] {
    open_checkpoint $checkpoint
    if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected replay part"}
    set details [open "$case-target-pips.tsv" w]
    puts $details "net\tpip"
    dict for {owner pairs} $changes {
        set net [get_nets -hierarchical -filter [format {NAME == "%s"} $owner]]
        if {[llength $net] != 1} {error "Missing affected net $owner in $case"}
        set pips [lsort -unique [get_pips -of_objects $net]]
        foreach pip $pips {puts $details "$owner\t$pip"}
        if {$case eq "original"} {
            set new_list $pips
            foreach pair $pairs {
                lassign $pair old new
                set old [device_pip_name $old]
                set new [device_pip_name $new]
                set index [lsearch -exact $new_list $old]
                if {$index < 0 || $new in $new_list} {error "Original route of $owner does not use $old instead of $new"}
                set new_list [lreplace $new_list $index $index $new]
            }
            dict set baseline $owner $pips
            dict set expected $owner [lsort $new_list]
        } else {
            set wanted [dict get [expr {$case eq "control" ? $baseline : $expected}] $owner]
            if {$pips ne $wanted} {error "Unexpected $case route PIPs on $owner"}
        }
    }
    close $details
    if {$case ne "original"} {
        set_property -dict {BITSTREAM.GENERAL.CRC Disable BITSTREAM.GENERAL.COMPRESS FALSE CFGBVS VCCO CONFIG_VOLTAGE 3.3 BITSTREAM.SEU.ESSENTIALBITS NO} [current_design]
        report_route_status -file "$case-route-status.rpt"
        write_bitstream -bin_file "$case.bit"
    }
    close_design
}
