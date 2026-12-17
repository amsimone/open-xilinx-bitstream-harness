# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 1 || [version -short] ne "2026.2" ||
        ![string match "*SW Build 6713330*" [version]]} {error "Expected the pinned Vivado and a checkpoint"}
open_checkpoint [lindex $argv 0]
if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected Basys 3 part"}
set delay [lsort [get_cells -hierarchical -filter {REF_NAME == IDELAYE2}]]
set sites [lsort [get_property LOC $delay]]
if {$sites ne {IDELAY_X0Y11 IDELAY_X0Y12}} {error "Unexpected IDELAY placement: $sites"}
set cells [lsort [get_cells -hierarchical]]
set nets [lsort [get_nets -hierarchical]]
set ports [lsort [get_ports]]
set layout [list [get_property LOC $cells] [get_property BEL $cells] [get_property ROUTE $nets] [get_property PACKAGE_PIN $ports]]
set settings {IDELAY_TYPE VAR_LOAD_PIPE PIPE_SEL TRUE CINVCTRL_SEL TRUE HIGH_PERFORMANCE_MODE FALSE SIGNAL_PATTERN DATA}
set results [open settings.tsv w]
puts $results "case\tIDELAY_TYPE\tPIPE_SEL\tCINVCTRL_SEL\tHIGH_PERFORMANCE_MODE\tSIGNAL_PATTERN\tresult"
foreach {case overrides} {
    base {}
    ordinary_load {IDELAY_TYPE VAR_LOAD PIPE_SEL FALSE}
    variable {IDELAY_TYPE VARIABLE PIPE_SEL FALSE}
    no_cinv {CINVCTRL_SEL FALSE}
    performance {HIGH_PERFORMANCE_MODE TRUE}
    clock_signal {SIGNAL_PATTERN CLOCK}
} {
    set requested [dict merge $settings $overrides]
    if {[catch {
        dict for {key want} $requested {
            if {[get_property $key $delay] ne [lrepeat 2 $want]} {set_property $key $want $delay}
            if {[get_property $key $delay] ne [lrepeat 2 $want]} {error "Unexpected IDELAY property $key"}
        }
        if {[list [get_property LOC $cells] [get_property BEL $cells] [get_property ROUTE $nets] [get_property PACKAGE_PIN $ports]] ne $layout} {
            error "The fixed physical design changed in $case"
        }
        write_bitstream "$case.bit"
    } message]} {
        puts "Rejected $case: $message"
        set result rejected
    } else {
        set result generated
    }
    puts $results [join [concat $case [dict values $requested] $result] "\t"]
    flush $results
}
close $results
