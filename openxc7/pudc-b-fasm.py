#!/usr/bin/env python3
"""Write the FASM features Vivado sets on the PUDC_B pin: an input-only buffer with a pull-up.

Vivado configures the dedicated PUDC_B pin in every bitstream, and the open flow leaves it unset.
Fixed-route replays add these features to a control bitstream so the comparison can explain them.
The pin comes from the part's Project X-Ray package_pins.csv. PUDC_B is always the P side of an
L3 pair, which Project X-Ray names IOB_Y0.
"""
import csv
import sys
from pathlib import Path


def main():
    if len(sys.argv) != 2:
        raise SystemExit(f"Usage: {sys.argv[0]} <package_pins.csv>")
    rows = [row for row in csv.DictReader(Path(sys.argv[1]).open())
            if row["pin_function"].startswith("IO_L3P_T0_DQS_PUDC_B_")]
    if len(rows) != 1:
        raise SystemExit(f"Expected one PUDC_B pin in {sys.argv[1]}, found {len(rows)}")
    tile = rows[0]["tile"]
    if not tile.startswith(("LIOB33_", "RIOB33_")):
        raise SystemExit(f"PUDC_B is in {tile}; only HR I/O tiles are supported")
    prefix = f"{tile}.IOB_Y0"
    print(f"{prefix}.LVCMOS12_LVCMOS15_LVCMOS18_LVCMOS25_LVCMOS33_LVDS_25_LVTTL_SSTL135_SSTL15_TMDS_33.IN_ONLY")
    print(f"{prefix}.LVCMOS25_LVCMOS33_LVTTL.IN")
    print(f"{prefix}.PULLTYPE.PULLUP")


if __name__ == "__main__":
    main()
