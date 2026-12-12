# Basys 3 oscillator, first two slide switches, and first user LED.
set_property -dict {PACKAGE_PIN W5  IOSTANDARD LVCMOS33} [get_ports clk]
set_property -dict {PACKAGE_PIN V17 IOSTANDARD LVCMOS33} [get_ports switch0]
set_property -dict {PACKAGE_PIN V16 IOSTANDARD LVCMOS33} [get_ports switch1]
set_property -dict {PACKAGE_PIN U16 IOSTANDARD LVCMOS33} [get_ports led]
create_clock -period 10.000 [get_ports clk]
