#!/usr/bin/env python3
"""Test the BUFMRCE, PHASER_IN clock and HSTL/SSTL18 rows of a Project X-Ray database revision against Vivado.

prepare writes the cases and the absolute positions each must set or clear, read from the database, before Vivado
runs. verify decodes the bitstreams, compares every predicted position, and explains every change between cases
with the same placement and fixed routes. Upstream measured these rows on other parts.
"""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import random
import re

from compare_fasm_replay import coordinate, position, route_counts
from slicem_wide_ram import PART, TOOL, digest, json_text, read_stream
from verify_bufmr_inputs import ROWS, names
from verify_icap_sites import provenance
from verify_ram_reference import compact_masks
from verify_upstream_update import absolute, database, merge, rows
import xc7target

HERE = Path(__file__).resolve().parent
SOURCES = ("upstream_clock_io_probe.v", "upstream_clock_io_probe.tcl", "basys3.xdc")
REGIONS = {0: 3, 1: 2}
BLOCKS = ("CA", "DB", "CA", "DB")
# The Basys 3 package bonds both MRCC pairs only in some regions. The larger package holds the same die.
CLOCK_PADS = {(0, 0): PART, (0, 1): "xc7a35tcsg324-1", (0, 2): PART, (1, 0): PART, (1, 1): "xc7a35tcsg324-1"}
SLEW_GROUPS = {"HSTL_II_18_SSTL18_I_SSTL18_II": ("HSTL_II_18", "SSTL18_I", "SSTL18_II"),
               "HSTL_I_HSTL_II_HSTL_I_18": ("HSTL_I", "HSTL_II", "HSTL_I_18")}
STANDARDS = ("HSTL_I", "HSTL_II", "HSTL_I_18", "HSTL_II_18", "SSTL18_I", "SSTL18_II")
IO_ROWS = [f"IOB_Y{y}.{name}" for y in (0, 1) for name in
           ("HSTL_II.DRIVE.I_FIXED", "HSTL_II_18.DRIVE.I_FIXED", *(f"{group}.SLEW.FAST" for group in SLEW_GROUPS))]


def bufmr_features(column, source, target, index, phaser, channel, clkint, kind, initial, inverted):
    hclk, _, _ = names(column, source)
    there, lower, upper = names(column, target)
    spot, half = "ABCD".index(phaser), "DOWN" if phaser in "AB" else "UP"
    tile = lower if phaser in "AB" else upper
    mux = f"CMT_PHASERREF_{'DOWN_' if phaser in 'AB' else ''}PHASERIN_{phaser}"
    origin = {0: "", 1: "_ABOVE", -1: "_BELOW"}[source - target]
    buffer = f"{hclk}.BUFMRCE.BUFMRCE_X0Y{index}"
    routed = [f"{hclk}.HCLK_CMT_BUFMR_INP{index}.HCLK_CMT_MUX_CLKINT_{clkint}",
              f"{tile}.{mux}.CMT_PHASER_{half}_PHASERREF{origin}{index}",
              f"{tile}.CMT_PHASER_IN_{BLOCKS[spot]}_RCLK.CMT_PHASER_IN_{BLOCKS[spot]}_PHASEREFCLK",
              f"{there}.HCLK_CMT_MUX_PHSR_PERFCLK{channel}.HCLK_CMT_PHASERIN_RCLK{spot}"]
    settings = {f"{buffer}.IN_USE": 1, f"{buffer}.ZINV_CE": 1 - inverted,
                f"{buffer}.CE_TYPE.ASYNC": int(kind == "ASYNC"), f"{buffer}.INIT_OUT": initial}
    return routed, settings


def bufmr_cases(own):
    """Each case is PHASER, channel, CLKINT, CE_TYPE, INIT_OUT, inverted CE."""
    cases = {}
    for spot, phaser in enumerate("ABCD"):
        for channel in range(4) if own else [spot]:
            cases[f"{phaser}{channel}"] = (phaser, channel, 0, "SYNC", 0, 0)
    if own:
        cases |= {"input": ("A", 0, 1, "SYNC", 0, 0), "async": ("A", 0, 0, "ASYNC", 0, 0),
                  "initial": ("A", 0, 0, "SYNC", 1, 0), "inverted": ("A", 0, 0, "SYNC", 0, 1),
                  "combined": ("D", 2, 1, "ASYNC", 1, 1)}
    return cases


def output_cases():
    """Uniform settings, then mixes over the pins at one bank voltage. The mixes are independent of the row grouping."""
    cases = {f"{name}-{slew}": [f"{name}/{slew}"] for name in STANDARDS for slew in ("SLOW", "FAST")}
    for seed in range(4):
        generator = random.Random(seed)
        pool = [f"{name}/{slew}" for name in STANDARDS if name.endswith("18") or name.startswith("SSTL18") for slew in ("SLOW", "FAST")]
        if seed % 2:
            pool = [f"{name}/{slew}" for name in ("HSTL_I", "HSTL_II") for slew in ("SLOW", "FAST")]
        cases[f"mixed-{seed}"] = [generator.choice(pool) for _ in range(53)]
    return cases


def plan(repository, revision):
    grid = json.loads(database(repository, revision, "xc7a50t/tilegrid.json"))
    kinds = ("HCLK_CMT", "HCLK_CMT_L", *(f"CMT_TOP_{s}_{h}" for s in "LR" for h in ("LOWER_T", "UPPER_B")))
    tables = {kind: rows(repository, revision, kind) for kind in kinds}

    def predict(routed, settings):
        expected = {}
        for feature, value in {**{name: 1 for name in routed}, **settings}.items():
            tile, name = feature.split(".", 1)
            bits = absolute(grid[tile], tables[grid[tile]["type"]][name])
            merge(expected, bits if value else {key: 1 - state for key, state in bits.items()})
        return {"features": routed + [name for name, value in settings.items() if value],
                "cleared": [name for name, value in settings.items() if not value], "expected": expected}

    designs = {}
    for column, count in REGIONS.items():
        for source in range(count):
            for target in range(max(0, source - 1), min(count, source + 2)):
                for index in (0, 1):
                    cases = {name: {"row": row, **predict(*bufmr_features(column, source, target, index, *row))}
                             for name, row in bufmr_cases(source == target).items()}
                    designs[f"bufmr-x{column}-{source}to{target}-{index}"] = {
                        "arguments": ["bufmr", column, source, target, index], "cases": cases}
    for (column, region), part in CLOCK_PADS.items():
        hclk, _, _ = names(column, region)
        routed, settings = [], {}
        for index in (0, 1):
            routed.append(f"{hclk}.HCLK_CMT_BUFMR_INP{index}.HCLK_CMT_CCIO{3 * index}")
            settings |= {f"{hclk}.BUFMRCE.BUFMRCE_X0Y{index}.{name}": value for name, value in
                         (("IN_USE", 1), ("ZINV_CE", 1), ("CE_TYPE.ASYNC", 0), ("INIT_OUT", 0))}
        designs[f"ccio-x{column}y{region}"] = {"arguments": ["ccio", part, column, region],
                                               "cases": {"reference": predict(routed, settings)}}
    designs["output"] = {"arguments": ["output"], "cases": {name: {"row": row} for name, row in output_cases().items()}}
    io = {kind: {name: rows(repository, revision, kind)[name] for name in IO_ROWS} for kind in ("LIOB33", "RIOB33")}
    return json.loads(json_text({"part": PART, "database_revision": revision, "designs": designs, "output_rows": io,
                                 "drivers_sha256": {name: digest(HERE / name) for name in SOURCES}}))


def state(bits, keys):
    return {key: int(coordinate(key) in bits) for key in keys}


def owner(grid, coord, kinds):
    frame = int(coord[0], 16)
    for name, tile in grid.items():
        block = tile["bits"].get("CLB_IO_CLK")
        if block and tile["type"].startswith(kinds):
            first = int(block["baseaddr"], 16)
            if first <= frame < first + block["frames"] and block["offset"] <= coord[1] < block["offset"] + block["words"]:
                return name
    return None


def unaccounted(args, grid, bits):
    """Set positions of the clock columns, minors 26 and up, that no fully matching database row explains."""
    present, explained, where = set(), set(), {}
    for name, tile in grid.items():
        if not tile["type"].startswith(("HCLK_CMT", "CMT_TOP_")):
            continue
        block = tile["bits"]["CLB_IO_CLK"]
        first, offset = int(block["baseaddr"], 16), block["offset"]
        have = {f"{int(f, 16) - first}_{(w - offset) * 32 + b}": (f, w, b) for f, w, b in bits
                if first + 26 <= int(f, 16) < first + 30 and offset <= w < offset + block["words"]}
        present |= set(have.values())
        if tile["type"].startswith("HCLK_CMT"):
            where |= {coord: f"{name}/{token}" for token, coord in have.items()}
        for tokens in rows_cache(args, tile["type"]).values():
            wanted = [token for token in tokens if token[0] != "!"]
            if wanted and all(token in have for token in wanted) and not any(token[1:] in have for token in tokens if token[0] == "!"):
                explained |= {have[token] for token in wanted}
    return sorted(where.get(coord, position(coord)) for coord in present - explained)


def check_clock(args, run, openxc7, grid, design, entry, seen):
    folder, result, images = run / design, {}, {}
    part = entry["arguments"][1] if entry["arguments"][0] == "ccio" else PART
    for case, prediction in entry["cases"].items():
        bits = images[case] = read_stream(openxc7, xc7target.part_yaml(openxc7, part), folder / f"{case}.bit")
        pips = (folder / f"{case}-pips.tsv").read_text()
        for feature in prediction["features"]:
            tile, sink, *source = feature.split(".")
            if sink != "BUFMRCE" and not re.search(rf"{tile}/\S*\.{source[0]}->>?{sink}\n", pips):
                raise ValueError(f"{design} {case} does not use {feature}")
        observed = state(bits, prediction["expected"])
        for key, value in observed.items():
            seen[key].add(value)
        # The only positions the rows may leave out are those of the completed fabric input rows.
        extra = set()
        for feature in prediction["features"]:
            tile, name = feature.split(".", 1)
            if name in ROWS:
                extra |= {f"{tile}/{token}" for token in set(ROWS[name]) - set(rows_cache(args, grid[tile]["type"])[name])}
        missing = unaccounted(args, grid, bits)
        if set(missing) != extra:
            raise ValueError(f"{design} {case} sets {missing}, expected {sorted(extra)} outside the database rows")
        result[case] = {"positions_missing_from_rows": missing, "features": prediction["features"], "cleared_features": prediction["cleared"],
                        "positions_checked": len(observed),
                        "mismatches": {k: v for k, v in observed.items() if v != prediction["expected"][k]},
                        "route_counts": route_counts(folder / f"{case}-route.rpt"),
                        "artifacts_sha256": {case + end: digest(folder / (case + end)) for end in (".bit", "-pips.tsv")}}
    if len(images) > 1:
        column, target = entry["arguments"][1], entry["arguments"][3]
        ioi = f"HCLK_IOI3_X{113 if column else 1}Y{26 + 52 * target}"
        base = next(iter(images))
        # The clock column's own frames, minors 26 and up, over every region.
        columns = {int(grid[names(column, region)[0]]["bits"]["CLB_IO_CLK"]["baseaddr"], 16) for region in range(REGIONS[column])}
        allowed = {key for case in (base,) for key in entry["cases"][case]["expected"]}
        for case, bits in images.items():
            explained = allowed | entry["cases"][case]["expected"].keys()
            # The fabric input positions that the rows leave out change with the input.
            hclk = grid[names(column, entry["arguments"][2])[0]]
            fabric = set(absolute(hclk, {token.split("/")[1] for name in (base, case) for token in result[name]["positions_missing_from_rows"]}))
            unexplained, elsewhere = [], Counter()
            for coord in bits ^ images[base]:
                minor = [int(coord[0], 16) - first for first in columns if 26 <= int(coord[0], 16) - first < 30]
                if minor:
                    if position(coord) not in explained | fabric:
                        unexplained.append(position(coord))
                elif owner(grid, coord, ("HCLK_IOI3",)) == ioi:
                    elsewhere["io_clock_tile"] += 1
                elif owner(grid, coord, ("INT_",)) and entry["cases"][case]["row"][2] != entry["cases"][base]["row"][2]:
                    elsewhere["fabric_routing_to_input"] += 1
                else:
                    unexplained.append(position(coord))
            result[case] |= {"unexplained_changes": sorted(unexplained), "other_changes": dict(elsewhere)}
    return result


def check_outputs(run, openxc7, grid, saved, seen):
    folder, tables = run / "output", saved["output_rows"]
    pins = [line.split("\t") for line in (folder / "pins.tsv").read_text().splitlines()]
    result = {}
    for case, prediction in saved["designs"]["output"]["cases"].items():
        bits = read_stream(openxc7, xc7target.part_yaml(openxc7), folder / f"{case}.bit")
        checked, wrong, matched, skipped = 0, [], Counter(), 0
        for index, pin, site, tile in pins:
            kind = grid[tile]["type"]
            if kind not in tables:
                skipped += 1
                continue
            standard, slew = prediction["row"][int(index) % len(prediction["row"])].split("/")
            y = int(site.rsplit("Y", 1)[1]) % 2
            for name in (row for row in IO_ROWS if row.startswith(f"IOB_Y{y}.")):
                _, group, setting = name.split(".", 2)
                wanted = standard == group if setting == "DRIVE.I_FIXED" else slew == "FAST" and standard in SLEW_GROUPS[group]
                expected = absolute(grid[tile], tables[kind][name])
                observed = state(bits, expected)
                for key, value in observed.items():
                    seen[key].add(value)
                checked += 1
                matched[f"{kind}.{name}"] += wanted and observed == expected
                # A row must match exactly the pins whose setting it names.
                if (observed == expected) != wanted:
                    wrong.append({"pin": pin, "tile": tile, "row": name, "setting": f"{standard}/{slew}", "wanted": wanted, "observed": observed})
        result[case] = {"rows_checked": checked, "pins": len(pins) - skipped, "pins_in_single_tiles": skipped, "mismatches": wrong,
                        "rows_matched": dict(sorted((k, v) for k, v in matched.items() if v)),
                        "route_counts": route_counts(folder / "base-route.rpt"), "bitstream_sha256": digest(folder / f"{case}.bit")}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("phase", choices=("prepare", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--repository", type=Path, required=True, help="Project X-Ray database Git checkout")
    parser.add_argument("--revision", required=True, help="full commit of the database revision under test")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    expected, saved = plan(args.repository, args.revision), args.run / "predictions.json"
    if args.phase == "prepare":
        args.run.mkdir()
        saved.write_text(json_text(expected))
        for design, entry in expected["designs"].items():
            (args.run / design).mkdir()
            (args.run / design / "arguments").write_text(" ".join(map(str, entry["arguments"])) + "\n")
            (args.run / design / "cases.tsv").write_text("".join(
                " ".join(map(str, (case, *values.get("row", ())))) + "\n" for case, values in entry["cases"].items()))
        return
    if json.loads(saved.read_text()) != expected:
        raise ValueError("The predictions differ from the database or the drivers changed")
    grid = json.loads(database(args.repository, args.revision, "xc7a50t/tilegrid.json"))
    designs, seen = {}, defaultdict(set)
    for design, entry in expected["designs"].items():
        if "SW Build 6713330 " not in (args.run / design / "native.log").read_text():
            raise ValueError(f"{design} was built with another Vivado")
        designs[design] = (check_outputs(args.run, args.openxc7, grid, expected, seen) if design == "output"
                           else check_clock(args, args.run, args.openxc7, grid, design, entry, seen))
    flat = {f"{design}/{case}": values for design, cases in designs.items() for case, values in cases.items()}
    confirmed, failed, incomplete = set(), set(), {}
    for name, values in flat.items():
        if name.startswith("output/"):
            confirmed |= values["rows_matched"].keys()
            failed |= {f"{grid[wrong['tile']]['type']}.{wrong['row']}" for wrong in values["mismatches"]}
            continue
        wrong = values["mismatches"].keys()
        for feature in values["features"] + values["cleared_features"]:
            tile, row = feature.split(".", 1)
            kind = grid[tile]["type"]
            keys = absolute(grid[tile], rows_cache(args, kind)[row]).keys()
            if keys & wrong:
                failed.add(f"{kind}.{row}")
            elif row in ROWS:
                incomplete[f"{kind}.{row}"] = {"database": rows_cache(args, kind)[row], "complete": ROWS[row]}
            elif feature in values["features"]:
                confirmed.add(f"{kind}.{row}")
    print(json_text({**TOOL, "status": "controlled-database-clock-io-measured", "database_revision": args.revision,
                     "scope": "BUFMRCE settings and inputs, the PHASER_IN reference mux and its clock route-through, PHASER_IN "
                              "performance clocks, and HSTL and SSTL18 outputs. Vivado bitstreams only; no open build or board check.",
                     "predictions_sha256": digest(saved), "drivers_sha256": expected["drivers_sha256"],
                     **provenance(args.openxc7, xc7target.part_yaml(args.openxc7)),
                     "rows_confirmed": sorted(confirmed - failed), "rows_failed": sorted(failed), "rows_incomplete": incomplete,
                     "prediction_failures": {name: values["mismatches"] for name, values in flat.items() if values["mismatches"]},
                     "unexplained_changes": {name: values["unexplained_changes"] for name, values in flat.items() if values.get("unexplained_changes")},
                     "designs": designs,
                     "controlled_frame_masks": compact_masks({coordinate(key) for key, states in seen.items() if len(states) == 2})}), end="")


CACHE = {}


def rows_cache(args, kind):
    if kind not in CACHE:
        CACHE[kind] = rows(args.repository, args.revision, kind)
    return CACHE[kind]


if __name__ == "__main__":
    main()
