# Run a coded RAMB36 INIT sweep on a fixed routed checkpoint.
if {$argc != 3} {
    error "Expected a routed checkpoint, a RAMB36 site list and an INIT sweep TSV"
}
lassign $argv checkpoint site_file matrix
open_checkpoint $checkpoint
set file [open $site_file r]
set requested [lsort [split [string trim [read $file]] "\n"]]
close $file
set ram [get_cells -hierarchical -filter {REF_NAME == RAMB36E1}]
set placed [get_property LOC $ram]
if {$requested ne [lsort $placed]} {
    error "RAMB36E1 placement does not match the requested sites"
}
set input [open $matrix r]
if {[gets $input] ne "case\tproperty\tvalue"} {
    error "Unexpected INIT sweep matrix header"
}
set cases {}
while {[gets $input line] >= 0} {
    lassign [split $line "\t"] name prop value
    if {![regexp {^(zero|plane_[0-9][0-9]|held_out)$} $name] ||
        ![regexp {^INIT(P)?_[0-9A-F]{2}$} $prop] ||
        ![regexp {^256'h[0-9a-f]{64}$} $value] ||
        [dict exists $cases $name $prop]} {
        error "Unexpected INIT sweep row: $line"
    }
    dict set cases $name $prop $value
}
close $input

set routes [get_property ROUTE [get_nets -hierarchical]]
report_route_status -file route-status.rpt
foreach {name properties} $cases {
    if {[dict size $properties] != 144} {
        error "$name does not set all RAMB36E1 INIT and INITP words"
    }
    set_property -dict $properties $ram
    if {[get_property LOC $ram] ne $placed ||
        [get_property ROUTE [get_nets -hierarchical]] ne $routes} {
        error "Placement or routing changed while writing $name"
    }
    write_bitstream "$name.bit"
}
