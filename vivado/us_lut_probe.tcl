# UltraScale+ LUT INIT probe on one slice.
# Usage: vivado -mode batch -source us_lut_probe.tcl -tclargs base <part> <site> <out_dir>
#        vivado -mode batch -source us_lut_probe.tcl -tclargs patterns <out_dir>
# base places probe_lut at <site>/A6LUT with I<n> locked to A<n+1> and probe_ff at <site>/AFF, routes, and
# writes routed.dcp, base.bit (LUT INIT 0, register INIT 0) with its logic location file, and site.tsv.
# patterns reopens routed.dcp and writes, with every other property unchanged:
#   lut<k>.bit, k = 0..5: INIT bit i set when bit k of i is set; lut6.bit: all 64 bits set;
#   ff.bit: register INIT 1, which calibrates bitstream offsets against the logic location file.
# Run base, seal predictions, then run patterns.
set mode [lindex $argv 0]
proc write_init {lut value file} {
    set_property INIT 64'h[format %016llx $value] $lut
    write_bitstream -force -bin_file $file
}
if {$mode eq "base"} {
    lassign [lrange $argv 1 end] part site out_dir
    file mkdir $out_dir
    set here [file dirname [file normalize [info script]]]
    read_verilog [file join $here us_lut_fixture.v]
    synth_design -top top -part $part
    # auto:<tile type>[:<k>] picks the k-th (default 0) lowest-numbered SLICE_X<n>Y0 site in a tile of that type.
    if {[string match auto:* $site]} {
        lassign [split $site :] - want skip
        if {$skip eq {}} { set skip 0 }
        set site {}
        foreach candidate [lsort -dictionary [get_sites -filter {NAME =~ SLICE_X*Y0}]] {
            if {[get_property TYPE [get_tiles -of_objects $candidate]] eq $want} {
                if {$skip == 0} { set site $candidate; break }
                incr skip -1
            }
        }
        if {$site eq {}} { error "No SLICE_X<n>Y0 site in a $want tile" }
    }
    set lut [get_cells probe_lut]
    set ff [get_cells probe_ff]
    set_property BEL A6LUT $lut
    set_property LOC $site $lut
    set_property BEL AFF $ff
    set_property LOC $site $ff
    set_property LOCK_PINS {I0:A1 I1:A2 I2:A3 I3:A4 I4:A5 I5:A6} $lut
    opt_design
    place_design
    route_design
    if {[get_property LOC $lut] ne $site || [get_property BEL $lut] ne "SLICEL.A6LUT" && [get_property BEL $lut] ne "SLICEM.A6LUT"} {
        error "probe_lut is at [get_property LOC $lut] [get_property BEL $lut]"
    }
    set_property INIT 64'h0000000000000000 $lut
    write_checkpoint -force [file join $out_dir routed.dcp]
    set tile [get_tiles -of_objects [get_sites $site]]
    set out [open [file join $out_dir site.tsv] w]
    puts $out "part\t$part"
    puts $out "site\t$site"
    puts $out "lut_bel\t[get_property BEL $lut]"
    puts $out "ff_bel\t[get_property BEL $ff]"
    puts $out "tile\t$tile"
    puts $out "tile_type\t[get_property TYPE $tile]"
    puts $out "clock_region\t[get_property CLOCK_REGION [get_sites $site]]"
    puts $out "lock_pins\t[get_property LOCK_PINS $lut]"
    close $out
    cd $out_dir
    write_bitstream -force -logic_location_file base.bit
} elseif {$mode eq "patterns"} {
    set out_dir [lindex $argv 1]
    open_checkpoint [file join $out_dir routed.dcp]
    cd $out_dir
    set lut [get_cells probe_lut]
    for {set k 0} {$k < 6} {incr k} {
        set value 0
        for {set i 0} {$i < 64} {incr i} {
            if {($i >> $k) & 1} { set value [expr {$value | (1 << $i)}] }
        }
        write_init $lut $value lut$k.bit
    }
    write_init $lut 0xffffffffffffffff lut6.bit
    set_property INIT 64'h0000000000000000 $lut
    # Calibrate against the first register of this slice that base.ll lists (an unloaded register is not listed).
    set site [get_property LOC $lut]
    set latch {}
    set ll [open base.ll r]
    while {[gets $ll line] >= 0} {
        if {[regexp "Block=$site Latch=(\[A-H\]Q2?)\\M" $line -> latch]} { break }
    }
    close $ll
    if {$latch eq {}} { error "base.ll lists no register in $site" }
    set bel [string map {Q2 FF2 Q FF} $latch]
    set reg [get_cells -of_objects [get_bels $site/$bel]]
    set_property INIT [expr {[get_property INIT $reg] eq "1'b1" ? "1'b0" : "1'b1"}] $reg
    set out [open ff-toggle.tsv w]
    puts $out "latch\t$latch\ncell\t$reg"
    close $out
    write_bitstream -force -bin_file ff.bit
} else {
    error "Expected base or patterns"
}
