# At each PHASER_IN site: write the native PHASER_IN_PHY image, then the same placement and routes with plain PHASER_IN.
if {[version -short] ne "2026.2" || ![string match "*SW Build 6713330*" [version]]} {error "Unexpected Vivado"}
set sites [open sites.tsv w]
puts $sites "case\tcheckpoint\tsite\tskipped_pins"
foreach {case checkpoint} $argv {
  open_checkpoint $checkpoint
  set old [get_cells -hierarchical -filter {REF_NAME == PHASER_IN_PHY}]
  if {[llength $old] != 1} {error "Expected one PHASER_IN_PHY in $checkpoint"}
  set loc [get_property LOC $old]
  write_bitstream -force $case-phy.bit
  set settings {}
  foreach p {CLKOUT_DIV DQS_BIAS_MODE FINE_DELAY FREQ_REF_DIV IS_RST_INVERTED MEMREFCLK_PERIOD OUTPUT_CLK_SRC PHASEREFCLK_PERIOD REFCLK_PERIOD SEL_CLK_OFFSET SYNC_IN_DIV_RST} {
    lappend settings $p [get_property $p $old]
  }
  if {[get_property BURST_MODE $old] ne "FALSE"} {error "BURST_MODE has no plain PHASER_IN equivalent"}
  set conns {}
  foreach pin [get_pins -of_objects $old] {
    set net [get_nets -quiet -of_objects $pin]
    if {[llength $net]} {lappend conns [get_property REF_PIN_NAME $pin] $net}
  }
  set routes {}
  foreach {name net} $conns {if {![string match <const* $net]} {dict set routes $net [get_property ROUTE $net]}}
  set_property DONT_TOUCH false $old
  foreach {name net} $conns {disconnect_net -net $net -objects [get_pins $old/$name]}
  remove_cell $old
  create_cell -reference PHASER_IN phaser_plain
  set_property -dict $settings [get_cells phaser_plain]
  set skipped {}
  foreach {name net} $conns {
    set pin [get_pins -quiet phaser_plain/$name]
    if {[llength $pin]} {connect_net -net $net -objects $pin} else {lappend skipped $name}
  }
  set_property LOC $loc [get_cells phaser_plain]
  place_design
  route_design -preserve
  dict for {net route} $routes {
    if {[get_property ROUTE $net] ne $route} {error "Route of $net changed at $loc"}
  }
  write_bitstream -force $case-plain.bit
  puts $sites [join [list $case $checkpoint $loc $skipped] "\t"]
  flush $sites
  close_design
}
close $sites
