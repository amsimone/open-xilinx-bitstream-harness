# UltraScale+ checks

These programs decode and check UltraScale+ bitstreams, so far for the ZCU104 part `xczu7ev-ffvc1156-2-e`. They need Vivado 2026.2, Python with NumPy, and a checkout of [prjuray-db](https://github.com/f4pga/prjuray-db). Every program states its arguments at the top. All results so far are in `devices/xczu7ev-ffvc1156-2-e/zcu104-baseline.json` of the definitions repository.

1. **Frame layout.** Write one bitstream with `BITSTREAM.GENERAL.PERFRAMECRC YES`. `frames.py list` reads the addresses of all frames from it.
2. **Tile grid.** `list_tiles.tcl` exports the tiles of the part, and `grid.py build` gives each one its frames and bits.
3. **Format.** `frames.py check` rebuilds normal bitstreams from their frames, with ECC and CRC computed anew, and compares them byte for byte. Use designs with LUT memories as well, because their contents do not count in the ECC.
4. **CLB and routing.** `generate_design.py` writes a random design, `build_design.tcl` implements it and exports what Vivado placed and routed. `check_rows.py` compares this with the rows of the database.
5. **Blocks.** `generate_block_design.py` writes designs with many DSP, block RAM and UltraRAM cells. `solve_settings.py` finds the positions of each setting. `block_model.py fit` writes the fields and `block_model.py check` predicts whole tiles from the settings.
6. **Clock tiles.** `generate_clock_design.py` and `generate_cascade_design.py` write designs that use the clock network. `clock_model.py rows` writes the rows of the clock tiles, and `clock_model.py check` predicts these tiles completely. The settings of MMCM and PLL are not covered.

Save the checksum of the fields before the bitstream of a test design exists. Vary the place of a cell in its tile, tied pins and tied clocks independently of its settings, and test at least one design of ordinary Verilog. Otherwise a rule can describe the place instead of the setting, and test designs made in the same way will not show it.
