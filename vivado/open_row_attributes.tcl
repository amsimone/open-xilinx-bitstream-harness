# Write bitstreams that set the last attribute rows no random design had reached: <xadc|gt|icap> <checkpoint> <output folder>.
# xadc sets the open register positions and then clears them. gt gives the transceivers five sets of dividers and modes, so
# each value has four counterexamples. icap writes the three port widths. The checkpoint must contain the block.
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Expected pinned Vivado"}
lassign $argv kind dcp out
open_checkpoint $dcp
set_property SEVERITY {Warning} [get_drc_checks]
proc save {name} { global out; if {[catch {write_bitstream -force $out/$name.bit} e]} {puts "@@ NO BIT $name $e"} else {puts "@@ OK $name"} }
proc put {cell k v} { if {[catch {set_property $k $v $cell} e]} {puts "@@ NOT SET $cell $k $v $e"} }
if {$kind eq "xadc"} {
  set wanted {40 0010 42 0002 43 2002 45 C008 46 0010 48 4000 49 0040 4C 0090 4D 0080 4E 4400 4F 1040 59 0008 5A 4000 5B 0006 5D 1180 5E 4006 5F 0258}
  set c [get_cells -hier -filter {REF_NAME == XADC}]
  puts "@@ SITE $c [get_tiles -of [get_sites -of $c]]"
  foreach {r v} $wanted { put $c INIT_$r 16'h$v }
  save xadc-set
  foreach {r v} $wanted { put $c INIT_$r 16'h[format %04X [expr "0xffff ^ 0x$v"]] }
  save xadc-clear
} elseif {$kind eq "gt"} {
  set n 0
  foreach {f0 r0 f1 r1 slide div} {1 16 16 5 PMA 16 10 20 3 16 OFF 8 20 8 6 4 PCS 16 5 1 4 1 AUTO 4 4 2 5 2 OFF 2} {
    foreach c [get_cells -hier -filter {REF_NAME == GTPE2_COMMON}] { if {!$n} {puts "@@ SITE $c [get_tiles -of [get_sites -of $c]]"}; put $c PLL0_FBDIV $f0; put $c PLL0_REFCLK_DIV $r0; put $c PLL1_FBDIV $f1; put $c PLL1_REFCLK_DIV $r1 }
    foreach c [get_cells -hier -filter {REF_NAME == GTPE2_CHANNEL}] { if {!$n} {puts "@@ SITE $c [get_tiles -of [get_sites -of $c]]"}; put $c RXSLIDE_MODE $slide; put $c TXOUT_DIV $div }
    save gt[string index [get_tiles -of [get_sites -of [get_cells -hier -filter {REF_NAME == GTPE2_COMMON}]]] 15]-$n; incr n
  }
} else {
  set c [lindex [get_cells -hier -filter {REF_NAME == ICAPE2}] 0]
  puts "@@ SITE $c [get_tiles -of [get_sites -of $c]]"
  foreach w {X8 X16 X32} { put $c ICAP_WIDTH $w; save icap-$w }
}
