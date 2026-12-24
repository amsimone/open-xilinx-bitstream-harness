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

## Hard blocks

The bench drives every pin of the blocks from one JTAG register, step by step, and compares the outputs with AMD's simulation models.

| File | Purpose |
| --- | --- |
| `block_bench.py` | Chooses random settings and writes the design, the patterns and the testbenches. |
| `build_bench.tcl`, `simulate_bench.sh`, `split_bench.py` | Build each variant with Vivado and simulate it. |
| `block_bits.py` | Writes the settings into the bits from the definitions, and compares with Vivado's bitstream. |
| `measure_bench.py` | Loads every variant, runs the patterns, and compares the answers with the simulation. Its function `defined` lists what is left out. |
| `flip_rows.py` | Loads every setting bit with the wrong value and reports which ones the bench can notice. |
| `clock_bench.py`, `build_clock_bench.tcl`, `clock_bits.py`, `measure_clocks.py` | The same for an MMCM and a PLL: frequency, duty cycle and phase of all outputs. |

## Delays

| File | Purpose |
| --- | --- |
| `net_model.py` | Computes wire delays from the electrical data in the Project X-Ray database, and compares them with Vivado's. |
| `net_delays.tcl` | Exports the routed nets of a design with Vivado's delays. |
| `wire_data.tcl` | Exports the electrical data that Vivado uses, to check the database. Its output is AMD's data, so keep it out of the repository. |
| `ring_paths.py` | Writes a design with 32 random logic paths, closed to rings. |
| `chip_model.py` | Fits `net_model.py` to one chip, predicts route changes and complete paths, and compares. |

`delay_model.py` is the older model with one constant per kind of wire. `chip_model.py` replaces it.

`jtag.py`, `measure_routes.py`, `measure_bench.py`, `measure_clocks.py`, `flip_rows.py measure` and `live_routes.py` need `pyftdi`, and the last one `pyyaml`. `delay_model.py` needs `numpy`. All scripts that read the database, `delay_model.py` included, need the `prjxray` package of the OpenXC7 environment.

`live_routes.py` has only run on routes of a design without LUT RAM or shift registers. A frame write replaces the contents of such cells in the same frames, so do not use it there. It also leaves out the `CTL0` write that Vivado puts before its frames.

`measure_routes.py` skips the first sweep after a load, because one count there once read 0. The cause is not known.

Save the predictions before measuring. Run `check_bitstream.py` on any stream that `patch_routes.py` did not write; the latter runs the same checks.
