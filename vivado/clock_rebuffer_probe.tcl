# Add active loads across the device to distinguish rebuffer enable bits.
if {$argc != 1} {
    error "Expected the Vivado replay DCP"
}
open_checkpoint [lindex $argv 0]
set design [current_design]
set buffer [get_cells -hierarchical -filter {REF_NAME == BUFGCTRL}]
if {[llength $buffer] != 1} {
    error "Expected the replay's single global clock buffer"
}
puts "Global clock buffer: [get_property LOC $buffer]"
set clock_net [get_nets -of_objects [get_pins "$buffer/O"]]
reset_property IS_ROUTE_FIXED $clock_net
reset_property FIXED_ROUTE $clock_net
route_design -unroute -nets $clock_net

set gnd [get_nets {<const0>}]
set vcc [get_nets {<const1>}]
if {[llength $gnd] != 1 || [llength $vcc] != 1} {
    error "Expected the existing constant nets"
}

set out [open regions.tsv w]
puts $out "region\tsite"
set occupied [get_property LOC [get_cells -hierarchical -filter {IS_PRIMITIVE}]]
foreach region [get_clock_regions] {
    set site {}
    foreach candidate [lsort -dictionary [get_sites -of_objects $region -filter {SITE_TYPE == SLICEL}]] {
        if {$candidate ni $occupied} {
            set site $candidate
            break
        }
    }
    if {$site eq {}} {
        # A region without fabric slices, such as the Zynq processing system area, gets no load.
        if {[llength [get_sites -quiet -of_objects $region -filter {SITE_TYPE == SLICEL}]] == 0} {
            puts $out "$region\tnone"
            continue
        }
        error "No available SLICEL AFF in $region"
    }
    set name "regional_ff_$region"
    create_cell -reference FDRE $name
    set ff [get_cells $name]
    create_net "feedback_$region"
    set feedback [get_nets "feedback_$region"]
    connect_net -net $clock_net -objects [get_pins "$ff/C"]
    connect_net -net $vcc -objects [get_pins "$ff/CE"]
    connect_net -net $gnd -objects [get_pins "$ff/R"]
    connect_net -net $feedback -objects [get_pins [list "$ff/Q" "$ff/D"]]
    place_cell [list $ff "$site/AFF"]
    puts $out "$region\t$site"
}
close $out

route_design
report_route_status -file route-status.rpt
write_checkpoint clock-expanded.dcp
write_bitstream -bin_file clock-expanded.bit
