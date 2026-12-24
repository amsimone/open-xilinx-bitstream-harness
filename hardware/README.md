# Tests on a real board

These tools load bitstreams that Vivado did not write on a Basys 3, and measure wire delays on the chip. They write only the volatile configuration memory. `jtag.py` drives the USB port with `pyftdi` and needs write access to the device; Vivado's `52-xilinx-digilent-usb.rules` gives it.

| File | Purpose |
| --- | --- |
| `fasm_to_ledger.py` | Resolves the FASM of nextpnr with the corrected rows, for `xc7-bitstream assemble`. |
| `check_bitstream.py` | Run this before loading anything. It fails on an unexplained position, a wire with two sources, or a pad that may not drive. |
| `ring_oscillators.py` | Writes a design with 32 oscillators that each have one wire under test, counted against the 100 MHz clock and read over JTAG. |
| `build_instrument.tcl` | Builds that design with Vivado. |
| `route_variants.tcl` | Proposes random routes for these wires and writes Vivado's delays. |
| `patch_routes.py` | Exchanges the routes in the bits of the base design. |
| `measure_routes.py` | Loads each variant and measures the periods. |
| `live_routes.py` | Exchanges the routes frame by frame in the running design. It opens the old route before it closes the new one. |
| `readback.tcl`, `compare_readback.py` | Read the configuration back through Vivado's hardware server and compare it with the stream. |
| `delay_model.py` | Fits wire delays to Vivado or to the chip, writes predictions, and compares them with measurements. |

`jtag.py`, `measure_routes.py` and `live_routes.py` need `pyftdi`, and the last one `pyyaml`. `delay_model.py` needs `numpy`. All scripts that read the database, `delay_model.py` included, need the `prjxray` package of the OpenXC7 environment.

`live_routes.py` has only run on routes of a design without LUT RAM or shift registers. A frame write replaces the contents of such cells in the same frames, so do not use it there. It also leaves out the `CTL0` write that Vivado puts before its frames.

`measure_routes.py` skips the first sweep after a load, because one count there once read 0. The cause is not known.

Save the predictions before measuring. Run `check_bitstream.py` on any stream that `patch_routes.py` did not write; the latter runs the same checks.
