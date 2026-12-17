# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc ni {2 3 4} || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {error "Expected the pinned Vivado, checkpoint and controls"}
lassign $argv checkpoint table site primitive
if {$primitive eq {}} {set primitive MMCME2_ADV}
if {$primitive ni {MMCME2_ADV PLLE2_ADV PHASER_IN_PHY}} {error "Unexpected clock primitive $primitive"}
if {$site eq {}} {set site "${primitive}_X1Y0"}
if {$site ni [list "${primitive}_X1Y0" "${primitive}_X1Y1" {*}[expr {$primitive eq "PHASER_IN_PHY" ? "PHASER_IN_PHY_X1Y4" : ""}]]} {error "Unexpected $primitive site $site"}
open_checkpoint $checkpoint
if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected target part"}
set cell [get_cells -hierarchical -filter "REF_NAME == $primitive"]
report_property -all -file properties.rpt $cell
if {[llength $cell] != 1 || [get_property LOC $cell] ne $site} {error "Unexpected $primitive placement"}
set nets [lsort [get_nets -hierarchical]]
set cells [lsort [get_cells -hierarchical]]
set layout [list [get_property LOC $cells] [get_property BEL $cells] [get_property ROUTE $nets]]
set cases {}
set original {}
set input [open $table r]
while {[gets $input row] >= 0} {
    lassign [split $row "\t"] case settings
    if {![regexp {^[a-z0-9_]+$} $case] || [dict exists $cases $case]} {error "Invalid clock configuration case $case"}
    dict set cases $case $settings
    dict for {property value} $settings {
        dict set original $property [get_property $property $cell]
    }
}
close $input
set log [open settings.tsv w]
puts $log "case\tsettings\tstatus"
dict for {case settings} $cases {
    set wanted [dict merge $original $settings]
    if {[catch {
        dict for {property value} $wanted {
            set old [get_property $property $cell]
            if {$value ne $old} {set_property $property $value $cell}
            set current [get_property $property $cell]
            if {[string is boolean -strict $value] && [string is boolean -strict $current]} {
                set matches [expr {!$value == !$current}]
            } elseif {[string is double -strict $value] && [string is double -strict $current]} {
                set matches [expr {$value == $current}]
            } else {
                set matches [string equal -nocase $value $current]
            }
            if {!$matches} {error "$case/$property expected $value, measured $current"}
        }
        if {[list [get_property LOC $cells] [get_property BEL $cells] [get_property ROUTE $nets]] ne $layout} {
            error "Fixed routes or placement changed during $case"
        }
        write_bitstream "$case.bit"
    } message]} {
        puts "Rejected $case: $message"
        set status rejected
    } else {
        set status generated
    }
    puts $log [join [list $case $settings $status] "\t"]
    flush $log
}
close $log
