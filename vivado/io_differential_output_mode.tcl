if {$argc != 1 || [version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {
    error "Expected pinned Vivado and one differential output standard"
}
set mode [lindex $argv 0]
open_checkpoint reference.dcp
set ports [get_ports {positive[*] negative[*]}]
proc snapshot {} {
    set cells {}
    foreach cell [get_cells -hierarchical] {
        dict set cells $cell [list [get_property REF_NAME $cell] [get_property LOC $cell] [get_property BEL $cell]]
    }
    set routes {}
    foreach net [get_nets -hierarchical] {
        dict set routes $net [get_property ROUTE $net]
    }
    set layout {}
    foreach name [lsort [dict keys $cells]] {lappend layout $name [dict get $cells $name]}
    set routed {}
    foreach name [lsort [dict keys $routes]] {lappend routed $name [dict get $routes $name]}
    return [list $layout $routed]
}
set physical [snapshot]
set pins [get_property PACKAGE_PIN $ports]
set_property IOSTANDARD $mode $ports
if {[snapshot] ne $physical || [get_property PACKAGE_PIN $ports] ne $pins} {
    error "The selected differential mode requires a different physical design"
}
if {[lsearch -all -inline -not -exact [get_property IOSTANDARD $ports] $mode] ne {}} {
    error "Vivado did not retain the requested mode on every port"
}
write_bitstream "native-$mode.bit"
if {[snapshot] ne $physical || [get_property PACKAGE_PIN $ports] ne $pins} {
    error "Physical design changed during bitstream generation"
}
