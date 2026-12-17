# XC7_PART selects the target part; the default is the Basys 3 part.
proc xc7_part {} {if {[info exists ::env(XC7_PART)]} {return $::env(XC7_PART)}; return xc7a35tcpg236-1}
if {$argc != 3 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado and <bias|tmds> <pilot|non-dqs|transfer> <RTL>"
}
lassign $argv kind profile rtl
set has34 [expr {$profile eq "transfer"}]
if {$kind ni {bias tmds} || $profile ni {pilot non-dqs transfer} ||
        ($kind eq "tmds" && $profile eq "non-dqs")} {
    error "Invalid experiment type or profile"
}
if {$has34} {
    set top differential_input_probe
    set pair14 {N18 N19}
} else {
    set top differential_input_single
    if {$kind eq "bias" && $profile eq "pilot"} {
        set pair14 {U19 V19}
    } else {
        set pair14 {V16 V17}
    }
}
read_verilog $rtl
synth_design -top $top -part [xc7_part]
if {$kind eq "bias"} {
    set standard DIFF_SSTL15
    set output_standard LVCMOS15
    set_property INTERNAL_VREF 0.750 [get_iobanks [expr {$has34 ? {14 34} : {14}}]]
} else {
    set standard LVDS_25
    set output_standard LVCMOS33
}

proc configure_pair {bank pins standard} {
    foreach port [list p$bank n$bank] pin $pins {
        set_property -dict [list PACKAGE_PIN $pin IOSTANDARD $standard DIFF_TERM FALSE] [get_ports $port]
    }
}
configure_pair 14 $pair14 $standard
if {$has34} {configure_pair 34 {T1 U1} $standard}
set_property -dict [list PACKAGE_PIN U16 IOSTANDARD $output_standard] [get_ports led]
set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property BITSTREAM.GENERAL.COMPRESS FALSE [current_design]
set_property BITSTREAM.GENERAL.CRC DISABLE [current_design]
set_property BITSTREAM.SEU.ESSENTIALBITS NO [current_design]
opt_design
place_design
route_design
write_checkpoint reference.dcp
report_route_status -file route-status.rpt

set nets [get_nets -hierarchical]
set routes [get_property ROUTE $nets]
set cells [get_cells -hierarchical]
set placement [list [get_property LOC $cells] [get_property BEL $cells]]
set original_pins [get_property PACKAGE_PIN [get_ports]]
set log [open settings.tsv w]
puts $log "case\tvalue14\tvalue34\tlow_power14\tlow_power34"
if {$kind eq "bias"} {
    if {$has34} {
        set cases {
            baseline FALSE FALSE TRUE TRUE
            bank14 TRUE FALSE TRUE TRUE
            bank34 FALSE TRUE TRUE TRUE
            both TRUE TRUE TRUE TRUE
            both_full_power_bank14 TRUE TRUE FALSE TRUE
        }
    } else {
        set cases {
            baseline FALSE FALSE TRUE TRUE
            bias TRUE FALSE TRUE TRUE
            full_power FALSE FALSE FALSE TRUE
            bias_full_power TRUE FALSE FALSE TRUE
        }
    }
} elseif {$has34} {
    set cases {
        baseline LVDS_25 LVDS_25 TRUE TRUE
        bank14 TMDS_33 LVDS_25 TRUE TRUE
        bank34 LVDS_25 TMDS_33 TRUE TRUE
        both TMDS_33 TMDS_33 TRUE TRUE
    }
} else {
    set cases {baseline LVDS_25 LVDS_25 TRUE TRUE tmds TMDS_33 LVDS_25 TRUE TRUE}
}
foreach {name value14 value34 low14 low34} $cases {
    foreach bank [expr {$has34 ? {14 34} : {14}}] value [list $value14 $value34] low [list $low14 $low34] {
        set positive [get_ports p$bank]
        if {$kind eq "bias"} {
            set_property -dict [list DQS_BIAS $value IBUF_LOW_PWR $low] $positive
            set receiver [get_cells rx$bank]
            set readback [get_property DQS_BIAS $receiver]
            if {![string is boolean -strict $readback] || !$readback != !$value} {
                error "Bank $bank reported DQS_BIAS '$readback' for $name instead of '$value'"
            }
        } else {
            set ports [get_ports [list p$bank n$bank]]
            set_property IOSTANDARD $value $ports
            if {[get_property IOSTANDARD $ports] ne [lrepeat 2 $value]} {
                error "Unexpected standard for Bank $bank in $name"
            }
        }
    }
    if {[get_property ROUTE $nets] ne $routes || [get_property PACKAGE_PIN [get_ports]] ne $original_pins ||
            [list [get_property LOC $cells] [get_property BEL $cells]] ne $placement} {
        error "Routes, package pins, or placement changed in $name"
    }
    write_bitstream "$name.bit"
    puts $log [join [list $name $value14 $value34 $low14 $low34] \t]
    flush $log
}
close $log
