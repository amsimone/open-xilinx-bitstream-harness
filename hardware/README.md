# Tests on a real board

These tools load bitstreams that Vivado did not write on a Basys 3, and measure wire delays on the chip. They write only the volatile configuration memory. `jtag.py` drives the USB port with `pyftdi` and needs write access to the device; Vivado's `52-xilinx-digilent-usb.rules` gives it.

| File | Purpose |
| --- | --- |
| `fasm_to_ledger.py` | Resolves the FASM of nextpnr with the corrected rows, for `xc7-bitstream assemble`. |
| `check_bitstream.py` | Run this before loading anything. It fails on an unexplained position, a wire with two sources, or a pad that may not drive. |
| `ring_oscillators.py` | Writes a design with 32 oscillators that each have one wire under test, counted against the 100 MHz clock and read over JTAG. |
| `route_variants.tcl` | Proposes random routes for these wires and writes Vivado's delays. |
| `patch_routes.py` | Exchanges the routes in the bits of the base design. |
| `measure_routes.py` | Loads each variant and measures the periods. |
| `live_routes.py` | Exchanges the routes frame by frame in the running design. It opens the old route before it closes the new one. |
| `delay_model.py` | Fits wire delays to Vivado or to the chip, writes predictions, and compares them with measurements. |

Save the predictions before measuring. Run `check_bitstream.py` on any stream that `patch_routes.py` did not write; the latter runs the same checks.
