"""Positions of an I/O pad of the high range banks as a function of its settings, from pad_fields.json.

Positions are those of the even site (IOB_Y0, bits 64-127 of the two-pad tile). The odd site has minor ^ 1 and 127 - bit.
A pair takes its P side from the table "p" and its N side from "n". 39_103 selects the second bias generator of the bank.
"""

import json
from pathlib import Path

FIELDS = json.loads((Path(__file__).resolve().parent / "pad_fields.json").read_text())
BIAS = "39_103"
BIASED = ("LVDS_25", "RSDS_25", "MINI_LVDS_25", "PPDS_25", "TMDS_33")
WINDOW = {f"{minor}_{bit}" for minor in (38, 39) for bit in range(64, 128)}
# Bias generators in HCLK_IOI3. Vivado allows two true differential output standards in a bank.
SHARED = "39_23 40_25 40_27 40_29 40_30 41_16 41_31"
BANK_ROWS = {
    "BIAS_0.TMDS_33": SHARED + " 38_27 38_28 41_19",
    "BIAS_0.PPDS_25": SHARED + " 38_23 38_24 38_25 !38_27 41_15 41_17 41_18 41_27 41_28 !41_14 !41_29",
    "BIAS_0.LVDS_25_MINI_LVDS_25_RSDS_25": SHARED + " 38_23 38_24 38_25 38_27 41_14 41_15 41_17 41_18 41_27 41_28 41_29",
    "BIAS_1.PPDS_25": "38_18 38_19 38_20 38_31 40_15 40_16 40_17 40_18 40_22 40_23 !39_31 !40_21 !40_24",
    "BIAS_1.LVDS_25_MINI_LVDS_25_RSDS_25": "38_18 38_19 38_20 38_31 39_31 40_15 40_16 40_17 40_18 40_21 40_22 40_23 40_24"}


def bank_feature(standard, generator):
    name = standard if standard in ("TMDS_33", "PPDS_25") else "LVDS_25_MINI_LVDS_25_RSDS_25"
    return f"BIAS_{generator}.{name}"


def pad_positions(settings, side="single", generator=0):
    """Set positions of one pad. settings has the primitive, its standard and the options that were given."""
    table, kind, standard = FIELDS[side], settings["primitive"], settings["standard"]
    drives, receives = kind.startswith(("O", "IO")), kind.startswith("I")
    driver = f"{standard}/{settings['DRIVE']}" if "DRIVE" in settings else standard
    slew = f"{standard}/{settings['SLEW']}" if "SLEW" in settings else standard
    codes = [table["driver"][driver if drives else "input"], table["slew"][slew if drives else "input"], table["receiver"][standard if receives else "output"],
             table["pull"][settings.get("PULLTYPE", "NONE")], table["termination"][settings.get("IN_TERM", "NONE")],
             table["low_power"][settings.get("IBUF_LOW_PWR", "TRUE") if receives else "TRUE"], table["step_down"][standard],
             table["diff_term"]["TRUE"] if settings.get("DIFF_TERM") == "TRUE" else "", "38_90" if settings.get("DQS_BIAS") == "TRUE" else "", BIAS if generator else ""]
    return set(" ".join(codes).split())


def pad_frame_positions(area, site):
    """The absolute position of every table position of a pad, given its tile's bits entry."""
    base, start, alias = int(area["baseaddr"], 16), area["offset"] * 32, area.get("alias")
    odd = not alias["start_offset"] if alias else int(site.rsplit("Y", 1)[1]) % 2
    result = {}
    for token in WINDOW:
        minor, bit = map(int, token.split("_"))
        minor, bit = (minor ^ 1, 127 - bit) if odd else (minor, bit)
        result[token] = base + minor, start + (bit % 64 if alias else bit)
    return result


def check_pads(grid, tile_of, choices, have):
    """Compares every pad that has a standard in choices. Returns differences, the explained positions and the expected bank features."""
    wrong, explained, features, banks = [], set(), set(), {}
    for name, settings in choices.items():
        if "standard" not in settings:
            continue
        column, y = settings["site"].rsplit("Y", 1)
        sides = [("p", settings["site"]), ("n", f"{column}Y{int(y) - 1}")] if settings["primitive"].endswith("DS") else [("single", settings["site"])]
        generators = set()
        for side, site in sides:
            area = grid[tile_of[site]]["bits"]["CLB_IO_CLK"]
            places = pad_frame_positions(area, site)
            generator = int(places[BIAS] in have) if settings["primitive"] == "OBUFDS" and settings["standard"] in BIASED else 0
            generators.add(generator)
            wanted = pad_positions(settings, side, generator)
            for token, place in places.items():
                if (place in have) != (token in wanted):
                    wrong.append(f"{name} {side} {token}")
                elif place in have:
                    explained.add(place)
        if settings["primitive"] == "OBUFDS" and settings["standard"] in BIASED:
            banks.setdefault(area["baseaddr"], {}).setdefault(settings["standard"], set()).update(generators)
    for column, standards in banks.items():
        tile = next(n for n, t in grid.items() if t["type"].startswith("HCLK_IOI") and t["bits"].get("CLB_IO_CLK", {}).get("baseaddr") == column)
        used = [(standard, *generators) for standard, generators in standards.items()]
        if any(len(entry) != 2 for entry in used) or len(used) > 1 and sorted(entry[1] for entry in used) != [0, 1]:
            wrong.append(f"{tile} generators {used}")
        features |= {(tile, bank_feature(standard, generator)) for standard, *rest in used for generator in rest}
    return wrong, explained, features
