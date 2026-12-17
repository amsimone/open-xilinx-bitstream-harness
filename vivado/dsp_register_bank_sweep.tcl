# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 2 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {
    error "Expected Vivado 2026.2 build 6713330, a routed DSP bank and a settings matrix"
}
open_checkpoint [lindex $argv 0]
set design [current_design]
if {[get_property PART $design] ne [xc7_part] ||
        [get_property BITSTREAM.GENERAL.COMPRESS $design] ||
        ![string equal -nocase [get_property BITSTREAM.GENERAL.CRC $design] "Disable"]} {
    error "Unexpected DSP part or stream settings"
}
set dsps [get_cells -hierarchical -filter {REF_NAME == DSP48E1}]
set cells [get_cells -hierarchical]
set nets [get_nets -hierarchical]
set placements [get_property LOC $cells]
set bels [get_property BEL $cells]
set routes [get_property ROUTE $nets]
report_route_status -file route-status.rpt
set by_site {}
foreach dsp $dsps site [get_property LOC $dsps] {
    if {[dict exists $by_site $site]} {error "Two DSPs are placed at $site"}
    dict set by_site $site [get_cells $dsp]
}
set attrs {AREG ACASCREG BREG BCASCREG ADREG ALUMODEREG CARRYINREG CARRYINSELREG CREG DREG INMODEREG MREG OPMODEREG PREG}
set source [open [lindex $argv 1] r]
set header [join [concat {case site} $attrs] "\t"]
if {[gets $source] ne $header} {error "Unexpected register settings header"}
set matrix {}
while {[gets $source row] >= 0} {
    lassign [split $row "\t"] name site
    if {![regexp {^[a-z0-9_]+$} $name] || ![dict exists $by_site $site] ||
            [dict exists $matrix $name $site]} {
        error "Unexpected DSP settings key $name/$site"
    }
    set values [lrange [split $row "\t"] 2 end]
    if {[llength $values] != [llength $attrs]} {error "Incorrect setting count at $name/$site"}
    dict set matrix $name $site $values
}
close $source
set log [open settings.tsv w]
puts $log $header
dict for {name settings} $matrix {
    if {[dict size $settings] != [llength $dsps]} {error "Incomplete register settings in $name"}
    dict for {site values} $settings {
        set cell [dict get $by_site $site]
        set props {}
        foreach key $attrs value $values {lappend props $key $value}
        set_property -dict $props $cell
        foreach key $attrs value $values {
            if {[get_property $key $cell] != $value} {error "Unexpected $key at $name/$site"}
        }
        if {![string is false -strict [get_property USE_DPORT $cell]] ||
                [get_property USE_PATTERN_DETECT $cell] ne "PATDET"} {
            error "DSP datapath mode changed at $name/$site"
        }
    }
    if {[get_property ROUTE $nets] ne $routes || [get_property LOC $cells] ne $placements ||
            [get_property BEL $cells] ne $bels} {
        error "Placement or routes changed in $name"
    }
    write_bitstream "$name.bit"
    dict for {site values} $settings {puts $log [join [concat [list $name $site] $values] "\t"]}
    flush $log
}
close $log
