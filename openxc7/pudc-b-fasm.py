#!/usr/bin/env python3
"""Write the FASM features Vivado sets on the PUDC_B pin: an input-only buffer with a pull-up.

Vivado configures the dedicated PUDC_B pin in every bitstream, and the open flow leaves it unset.
Fixed-route replays add these features to a control bitstream so the comparison can explain them.
The pin comes from the part's Project X-Ray package_pins.csv. PUDC_B is always the P side of an
L3 pair, which Project X-Ray names IOB_Y0.

With the open build's design.fasm as a second argument, a bank that the design runs at 1.2-1.8 V (an IOB in
the PUDC_B bank with a STEPDOWN feature) gets the low-voltage input buffer and STEPDOWN, as Vivado writes
them (measured on the Red Pitaya XC7Z010 bank 34); otherwise the pin gets the 2.5-3.3 V input buffer.
"""
import csv
import sys
from pathlib import Path


def main():
    if len(sys.argv) not in (2, 3):
        raise SystemExit(f"Usage: {sys.argv[0]} <package_pins.csv> [design.fasm]")
    pins = list(csv.DictReader(Path(sys.argv[1]).open()))
    rows = [row for row in pins if row["pin_function"].startswith("IO_L3P_T0_DQS_PUDC_B_")]
    if len(rows) != 1:
        raise SystemExit(f"Expected one PUDC_B pin in {sys.argv[1]}, found {len(rows)}")
    tile = rows[0]["tile"]
    if not tile.startswith(("LIOB33_", "RIOB33_")):
        raise SystemExit(f"PUDC_B is in {tile}; only HR I/O tiles are supported")
    bank_tiles = {row["tile"] for row in pins if row["bank"] == rows[0]["bank"]}
    low_voltage = len(sys.argv) == 3 and any(
        line.split(".", 1)[0] in bank_tiles and ".STEPDOWN" in line
        for line in Path(sys.argv[2]).read_text().splitlines())
    prefix = f"{tile}.IOB_Y0"
    print(f"{prefix}.LVCMOS12_LVCMOS15_LVCMOS18_LVCMOS25_LVCMOS33_LVDS_25_LVTTL_SSTL135_SSTL15_TMDS_33.IN_ONLY")
    if low_voltage:
        print(f"{prefix}.LVCMOS12_LVCMOS15_LVCMOS18.IN")
        print(f"{prefix}.LVCMOS12_LVCMOS15_LVCMOS18_SSTL135_SSTL15.STEPDOWN")
    else:
        print(f"{prefix}.LVCMOS25_LVCMOS33_LVTTL.IN")
    print(f"{prefix}.PULLTYPE.PULLUP")


if __name__ == "__main__":
    main()
