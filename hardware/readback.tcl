# Read the configuration of the connected board into <name>.bin.
open_hw_manager
connect_hw_server -quiet
open_hw_target
set d [lindex [get_hw_devices] 0]
current_hw_device $d
refresh_hw_device -update_hw_probes false $d
puts "DONE [get_property REGISTER.CONFIG_STATUS.BIT14_DONE_PIN $d] CRCERR [get_property REGISTER.CONFIG_STATUS.BIT00_CRC_ERROR $d] IDERR [get_property REGISTER.CONFIG_STATUS.BIT15_IDCODE_ERROR $d]"
if {[catch {readback_hw_device $d -force -bin_file [lindex $argv 0].bin} m]} {puts "READBACK $m"}
close_hw_target
disconnect_hw_server
