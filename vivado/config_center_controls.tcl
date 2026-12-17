# Add disabled configuration primitives to the same routed Basys 3 fixture.
# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 1 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado and baseline checkpoint"}
set input [lindex $argv 0]
foreach {label width dna} {base {} 0 icap32 X32 0 icap16 X16 0 icap8 X8 0 dna {} 1 combined X16 1} {
    open_checkpoint $input
    if {[get_property PART [current_design]] ne [xc7_part]} {error "Unexpected part"}
    set existing [lsort [get_cells -hierarchical -filter {IS_PRIMITIVE}]]
    set initial [list [get_property LOC $existing] [get_property BEL $existing]]
    set clock_cell [get_cells -hierarchical -filter {REF_NAME == BUFGCTRL}]
    set clock [get_nets -of_objects [get_pins $clock_cell/O]]
    set vcc [get_nets {<const1>}]
    set gnd [get_nets {<const0>}]
    if {[llength $clock] != 1 || [llength $vcc] != 1 || [llength $gnd] != 1} {error "Missing shared reference nets"}
    set changed [list $clock $vcc $gnd]
    # Some logical constant nets are aliases for one physical route.
    set shared {}
    foreach net $changed {
        set pips [lsort [get_pips -quiet -of_objects $net]]
        if {[llength $pips]} {lappend shared $pips}
    }
    set routes {}
    set unrelated {}
    foreach net [lsort [get_nets -hierarchical]] {
        if {$net in $changed} {continue}
        set route [get_property ROUTE $net]
        set pips [lsort [get_pips -quiet -of_objects $net]]
        if {$pips in $shared} {continue}
        lappend unrelated $net
        dict set routes $net $pips
        if {[llength $route]} {set_property FIXED_ROUTE $route $net}
    }
    foreach cell $existing {
        if {[get_property LOC $cell] ne {}} {set_property IS_LOC_FIXED TRUE $cell}
        if {[get_property BEL $cell] ne {}} {set_property IS_BEL_FIXED TRUE $cell}
    }
    if {$width ne {}} {
        create_cell -reference ICAPE2 cfg_probe
        set icap [get_cells cfg_probe]
        set_property -dict [list LOC ICAP_X0Y0 DONT_TOUCH TRUE ICAP_WIDTH $width] $icap
        connect_net -net $clock -objects [get_pins cfg_probe/CLK]
        connect_net -net $vcc -objects [get_pins {cfg_probe/CSIB cfg_probe/RDWRB}]
        connect_net -net $gnd -objects [get_pins -of_objects $icap -filter {REF_PIN_NAME =~ I\[*\]}]
    }
    if {$dna} {
        create_cell -reference DNA_PORT dna_probe
        set_property -dict {LOC DNA_PORT_X0Y0 DONT_TOUCH TRUE} [get_cells dna_probe]
        connect_net -net $clock -objects [get_pins dna_probe/CLK]
        connect_net -net $gnd -objects [get_pins {dna_probe/DIN dna_probe/READ dna_probe/SHIFT}]
    }
    if {$width ne {} || $dna} {
        reset_property IS_ROUTE_FIXED $changed
        reset_property FIXED_ROUTE $changed
        route_design -unroute -nets $changed
        if {$width ne {}} {place_cell [list $icap ICAP_X0Y0/ICAP]}
        if {$dna} {place_cell [list dna_probe DNA_PORT_X0Y0/DNA_PORT]}
        route_design -nets $changed
        foreach net $unrelated {
            set original [dict get $routes $net]
            set measured [lsort [get_pips -quiet -of_objects $net]]
            if {$measured ne $original} {error "Unrelated route changed on $net from $original to $measured in $label"}
        }
        set measured [list [get_property LOC $existing] [get_property BEL $existing]]
        if {$measured ne $initial} {
            error "Reference sites or BELs changed from $initial to $measured in $label"
        }
    }
    if {$width ne {} && ([get_property LOC $icap] ne "ICAP_X0Y0" || [get_property ICAP_WIDTH $icap] ne $width)} {error "ICAP control changed"}
    if {$dna && [get_property LOC [get_cells dna_probe]] ne "DNA_PORT_X0Y0"} {error "DNA control changed"}
    set report [open "$label-pips.tsv" w]
    puts $report "net\tpip"
    foreach net $changed {
        foreach pip [lsort [get_pips -quiet -of_objects $net]] {puts $report [join [list $net $pip] \t]}
    }
    close $report
    report_route_status -file "$label-route.rpt"
    write_checkpoint "$label.dcp"
    close_design
}
