if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Unexpected Vivado version"}
open_checkpoint [lindex $argv 0]
set bank [get_iobanks 14]
set ports [get_ports {switch0 switch1 led}]
set output [get_ports led]
set pins [get_property PACKAGE_PIN $ports]
if {[lsort $pins] ne {U16 V16 V17}} {error "Unexpected Bank 14 pins"}
set nets [get_nets -hierarchical]
set routes [get_property ROUTE $nets]
set original [get_property IOSTANDARD $ports]
set names [lsort [get_property NAME [get_io_standards -of_objects $bank]]]
set known {LVCMOS12 LVCMOS15 LVCMOS18 LVCMOS25 LVTTL}
set log [open census.tsv w]
puts $log "standard\tdirection\tdifferential\tdci\tvref\toutcome"
foreach name [linsert [lsearch -all -inline -not -exact $names LVCMOS33] 0 LVCMOS33] {
    set standard [get_io_standards $name]
    set direction [get_property DIRECTION $standard]
    set diff [get_property IS_DIFFERENTIAL $standard]
    set dci [get_property IS_DCI $standard]
    set vref [get_property VREF $standard]
    set outcome outside_scope
    if {$name in $known} {
        set outcome prior_sweep
    } elseif {$name ne "DEFAULT" && !$diff && !$dci && "INPUT" in $direction && "OUTPUT" in $direction &&
            [regexp {^[A-Z][A-Z0-9_]*$} $name]} {
        if {[catch {
            set_property IOSTANDARD $name $ports
            reset_property DRIVE $output
            reset_property SLEW $output
            if {[get_property HAS_VREF $standard]} {
                set_property INTERNAL_VREF $vref $bank
            } else {
                reset_property INTERNAL_VREF $bank
            }
            if {[get_property IOSTANDARD $ports] ne [lrepeat 3 $name] ||
                    [get_property PACKAGE_PIN $ports] ne $pins || [get_property ROUTE $nets] ne $routes} {
                error "I/O settings or physical routing changed unexpectedly in $name"
            }
            write_bitstream "$name.bit"
            set outcome generated
        } message]} {
            puts "Bank 14 did not generate $name with unchanged routes\n$message"
            set outcome rejected
        }
        foreach port $ports property $original {set_property IOSTANDARD $property $port}
        reset_property INTERNAL_VREF $bank
    }
    puts $log "$name\t$direction\t$diff\t$dci\t$vref\t$outcome"
    flush $log
}
close $log
