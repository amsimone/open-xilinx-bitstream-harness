# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Unexpected Vivado version"}
read_verilog probe.v
read_xdc pins.xdc
synth_design -top oserdes_probe -part [xc7_part]
set design [current_design]
set_property CFGBVS VCCO $design
set_property CONFIG_VOLTAGE 3.3 $design
set_property BITSTREAM.GENERAL.COMPRESS FALSE $design
set_property BITSTREAM.GENERAL.CRC DISABLE $design
set_property BITSTREAM.SEU.ESSENTIALBITS NO $design
opt_design
place_design
route_design
report_route_status -file route-status.rpt
write_checkpoint io.dcp
set cell [get_cells -hierarchical -filter {REF_NAME == OSERDESE2 && LOC == OLOGIC_X0Y43}]
if {[llength $cell] != 1} {error "Expected one OSERDES at package pin E19"}
set nets [get_nets -hierarchical]
set routes [get_property ROUTE $nets]
set log [open settings.tsv w]
puts $log "case\tdata_rate_tq\ttristate_width\tinit_oq\tinit_tq\tsrval_oq\tsrval_tq"
foreach {name rate width io it so st} {
    baseline DDR 4 0 0 0 0
    init_oq DDR 4 1 0 0 0
    init_tq DDR 4 0 1 0 0
    srval_oq DDR 4 0 0 1 0
    srval_tq DDR 4 0 0 0 1
    sdr SDR 1 0 0 0 0
    held_out SDR 1 1 0 0 1
    buffer BUF 1 0 0 0 0
} {
    set props [list DATA_RATE_TQ $rate TRISTATE_WIDTH $width INIT_OQ "1'b$io" INIT_TQ "1'b$it" SRVAL_OQ "1'b$so" SRVAL_TQ "1'b$st"]
    set_property -dict $props $cell
    foreach {property expected} $props {
        if {[get_property $property $cell] ne $expected} {error "Unexpected $property in $name"}
    }
    if {[get_property ROUTE $nets] ne $routes || [get_property LOC $cell] ne "OLOGIC_X0Y43"} {
        error "The physical design changed in $name"
    }
    write_bitstream "$name.bit"
    puts $log "$name\t$rate\t$width\t$io\t$it\t$so\t$st"
    flush $log
}
close $log
