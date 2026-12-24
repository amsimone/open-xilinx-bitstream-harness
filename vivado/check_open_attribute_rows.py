#!/usr/bin/env python3
"""Check the attribute rows closed with open_row_attributes.tcl: <openxc7 folder> <row list> <folder with one folder per bitstream>.

The part comes from XC7_PART. The row list has one database row per line, and other rows in it are ignored. Each row must be
present in every bitstream that asks for its value and absent in every other one of its kind. Prints the count, the rows that
fail and the SHA-256 of each bitstream. The transceiver bitstreams of the left and right side are gtL-<n> and gtR-<n>.
gtp-left has the common block of the left side with its PLL clocks from the fabric (GTGREFCLK).
"""

import hashlib
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hardware"))
from fasm_to_ledger import Rows
from slicem_wide_ram import read_stream
import xc7target

REVISION = "8d6875ce04dbc9917aae791811e2fa4a72217ab4"
NAMES = ("PLL0_FBDIV", "PLL0_REFCLK_DIV", "PLL1_FBDIV", "PLL1_REFCLK_DIV", "RXSLIDE_MODE", "TXOUT_DIV")
SETS = [dict(zip(NAMES, values)) for values in ((1, 16, 16, 5, "PMA", 16), (10, 20, 3, 16, "OFF", 8), (20, 8, 6, 4, "PCS", 16), (5, 1, 4, 1, "AUTO", 4), (4, 2, 5, 2, "OFF", 2))]
TILES = {"MONITOR_BOT": "MONITOR_BOT_X61Y183", "CFG_CENTER_MID": "CFG_CENTER_MID_X61Y136", "GTP_CHANNEL_2_MID_RIGHT": "GTP_CHANNEL_2_MID_RIGHT_X167Y35",
         "GTP_COMMON_MID_LEFT": "GTP_COMMON_MID_LEFT_X103Y23", "GTP_COMMON_MID_RIGHT": "GTP_COMMON_MID_RIGHT_X167Y23"}


def tests(row):
    """[(bitstream, whether the row must be present)], or None for a row that these bitstreams do not cover."""
    kind, feature = row.split(".", 1)
    if ".XADC." in row or "XADC" in feature:
        return [("xadc-set", True), ("xadc-clear", False)]
    if "ICAP_WIDTH" in feature:
        return [(f"icap-{width}", feature.endswith(width)) for width in ("X8", "X16", "X32")]
    parts = feature.split(".")
    if len(parts) == 3 and parts[1] in NAMES:
        side = "gtL-" if "LEFT" in kind else "gtR-"
        return [(f"{side}{at}", str(values[parts[1]]) == parts[2]) for at, values in enumerate(SETS)]
    if parts[-1] == "GTGREFCLK":
        return [("gtp-left", True)] + [(f"gtL-{at}", False) for at in range(len(SETS))]
    if parts[1].endswith("_FBDIV[4]"):  # bit 4 of the stored divider stands for a factor of 1
        return [(f"{'gtL-' if 'LEFT' in kind else 'gtR-'}{at}", values[parts[1][:-3]] == 1) for at, values in enumerate(SETS)]
    return None


def main():
    folder, listing, bitstreams = map(Path, sys.argv[1:])
    rows, part = Rows(folder / "src/prjxray-db", REVISION, folder), xc7target.part_yaml(folder)
    data = {path.parent.name: path for path in sorted(bitstreams.glob("*/reference.bit"))}
    bits = {name: {(int(frame, 16), word * 32 + bit) for frame, word, bit in read_stream(folder, part, path)} for name, path in data.items()}
    good, bad = 0, []
    for row in listing.read_text().split():
        if (wanted := tests(row)) is None:
            continue
        kind, feature = row.split(".", 1)
        positions = rows.positions(TILES[kind], feature)
        present = [all((spot in bits[name]) == bool(value) for spot, value in positions.items()) for name, _ in wanted]
        if positions and present == [value for _, value in wanted] and True in present and False in present:
            good += 1
        else:
            bad.append((row, present))
    print(good, "rows confirmed,", len(bad), "not", *bad, sep="\n" if bad else " ")
    for name, path in data.items():
        print(hashlib.sha256(path.read_bytes()).hexdigest(), name)


if __name__ == "__main__":
    main()
