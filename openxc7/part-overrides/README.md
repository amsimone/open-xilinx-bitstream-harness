# Project X-Ray part-file overrides

`openxc7/xc7target.py database <part>` returns the pinned Project X-Ray family database, except for a part
with a directory here (`<family>/<part>/`). That part gets an overlay root under `runs/prjxray-overlay/`:
symlinks to the pinned database, with the files below in place of that part's own. The pinned database
itself is never edited.

## spartan7/xc7s25csga225-1 (Digilent Cmod S7-25)

In the pinned database (a90f27c) this package's `part.yaml` is a 70-byte stub with no frame layout, and its
`part.json` has only the I/O banks. The frame layout belongs to the die, not the package, so both files take
the layout of the same XC7S25 die in its csga324 package:

- `part.yaml` is a byte copy of `spartan7/xc7s25csga324-1/part.yaml`
  (sha256 `416bacca2da6ce688db35453ccd3a479a06f362215faa1621658615b1bff39da`).
- `part.json` is the stub's own `part.json` (device, fabric, package, speed grade, I/O banks) with
  `global_clock_regions` and `idcode` from `spartan7/xc7s25csga324-1/part.json`. The two packages list the
  same I/O banks: 14 at X1Y26, 15 at X1Y78 and 34 at X100Y26.
- `package_pins.csv` is not overridden: the stub package's own pin list is complete.

Vivado's own xc7s25csga225-1 bitstream agrees with the borrowed layout. Its IDCODE is 0x037c4093, the same as
the csga324 part file. Its FDRI write is 309,868 words, which is 3,068 frames: the layout's 3,060 frames
plus 2 pad frames for each of its 4 frame rows. The board round (`builds/cmod-s7-25-blinky-seed1.json`)
compares a complete open build with a fixed-route Vivado replay frame by frame.
