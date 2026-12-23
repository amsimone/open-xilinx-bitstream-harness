#!/usr/bin/env python3
"""Test Project X-Ray rows added since the pinned database against Vivado on the Basys 3 part.

prepare writes the cases and the predictions, read from the given database revision, before Vivado runs.
verify decodes the bitstreams and compares every predicted position, and every change inside the tiles' own frames.
"""

import argparse
import json
import re
import subprocess
from pathlib import Path

from compare_fasm_replay import coordinate, position, route_counts
from slicem_wide_ram import PART, TOOL, digest, json_text, read_stream
from verify_icap_sites import provenance
from verify_ram_reference import compact_masks
import xc7target

HERE = Path(__file__).resolve().parent
SOURCES = ("upstream_update_probe.v", "upstream_update_probe.tcl", "basys3.xdc")
XADC_CASES = {"idle": 0, "live": 1, "clock": 2}


def database(repository, revision, name, family="artix7"):
    text = subprocess.check_output(["git", "-C", repository, "show", f"{revision}:{family}/{name}"], text=True)
    return text


def rows(repository, revision, kind):
    table = database(repository, revision, f"segbits_{kind.lower()}.db")
    return {row[0].split(".", 1)[1]: row[1:] for line in table.splitlines() if (row := line.split())}


def absolute(tile, tokens):
    block = tile["bits"]["CLB_IO_CLK"]
    result = {}
    for token in tokens:
        minor, bit = map(int, token.lstrip("!").split("_"))
        key = position((f"{int(block['baseaddr'], 16) + minor:08x}", block["offset"] + bit // 32, bit % 32))
        result[key] = int(token[0] != "!")
    return result


def merge(target, values):
    for key, value in values.items():
        if target.setdefault(key, value) != value:
            raise ValueError(f"The database assigns both states to {key}")


def perf_assignments(feedback):
    """Channel and regional mux of each source, covering every source-to-channel and channel-to-mux switch."""
    if feedback:
        return {f"feedback-{channel}-{cross}": [(channel, channel ^ cross)] for channel in range(4) for cross in (0, 1)}
    return {f"rotate{turn}-{cross}": [((i + turn) % 4, (i + turn) % 4 ^ cross) for i in range(4)]
            for turn in range(4) for cross in (0, 1)}


def plan(repository, revision):
    grid = json.loads(database(repository, revision, "xc7a50t/tilegrid.json"))
    cmt, hclk = rows(repository, revision, "CMT_TOP_R_LOWER_B"), rows(repository, revision, "HCLK_CMT")
    gtp, xadc = rows(repository, revision, "GTP_COMMON"), rows(repository, revision, "MONITOR_BOT")
    designs = {}
    for region in range(3):
        tiles = [f"CMT_TOP_R_LOWER_B_X8Y{9 + 52 * region}", f"HCLK_CMT_X8Y{26 + 52 * region}"]
        for feedback in (0, 1):
            cases = {}
            for name, assignment in perf_assignments(feedback).items():
                features, expected = [], {}
                for index, (channel, mux) in enumerate(assignment):
                    source = "CLKFBOUT" if feedback else f"CLKOUT{index}"
                    for tile, table, feature in (
                            (tiles[0], cmt, f"CMT_R_LOWER_B_CLK_PERF{channel}.CMT_LR_LOWER_B_MMCM_{source}"),
                            (tiles[1], hclk, f"HCLK_CMT_MUX_PHSR_PERFCLK{mux}.HCLK_CMT_MUX_MMCM_MUXED{channel}")):
                        features.append(f"{tile}.{feature}")
                        merge(expected, absolute(grid[tile], table[feature]))
                cases[name] = {"features": features, "expected": expected, "assignment": assignment}
            designs[f"perf-region{region}-{'feedback' if feedback else 'outputs'}"] = {
                "arguments": ["perf", str(region), str(feedback)], "tiles": tiles, "cases": cases}
    tile = "GTP_COMMON_X97Y127"
    for first in (0, 1):
        for second in (0, 1):
            features, expected = [], {}
            for index, selected in enumerate((first, second)):
                feature = f"IBUFDS_GTPE2_{index}_MGTCLKOUT.IBUFDS_GTPE2_{index}_ODIV2"
                bits = absolute(grid[tile], gtp[feature])
                merge(expected, bits if selected else {key: 1 - value for key, value in bits.items()})
                if selected:
                    features.append(f"{tile}.{feature}")
            designs[f"refclk-{first}{second}"] = {
                "arguments": ["refclk", str(first), str(second)], "tiles": [tile],
                "cases": {"reference": {"features": features, "expected": expected}}}
    tile = "MONITOR_BOT_X46Y79"
    for name, live in XADC_CASES.items():
        designs[f"xadc-{name}"] = {
            "arguments": ["xadc", str(live)], "tiles": [tile],
            "cases": {"reference": {"features": [f"{tile}.XADC.IN_USE"], "expected": absolute(grid[tile], xadc["XADC.IN_USE"])}}}
    return {"part": PART, "database_revision": revision, "designs": designs,
            "drivers_sha256": {name: digest(HERE / name) for name in SOURCES}}


def window(grid, tiles, bits):
    """The set positions inside the tiles' frames that hold no INT bits: minors 26 and up."""
    inside = set()
    for name in tiles:
        block = grid[name]["bits"]["CLB_IO_CLK"]
        first = int(block["baseaddr"], 16)
        inside |= {coord for coord in bits if first + 26 <= int(coord[0], 16) < first + block["frames"]
                   and block["offset"] <= coord[1] < block["offset"] + block["words"]}
    return inside


def verify(run, openxc7, repository, saved):
    layout = xc7target.part_yaml(openxc7)
    grid = json.loads(database(repository, saved["database_revision"], "xc7a50t/tilegrid.json"))
    result, seen = {}, {}
    for design, entry in saved["designs"].items():
        # Performance cases share fixed routes, so they are compared within one design.
        group = seen.setdefault(design if entry["arguments"][0] == "perf" else entry["arguments"][0], {})
        scope = set().union(*(case["expected"] for case in entry["cases"].values()))
        folder = run / design
        if not re.search(r"SW Build 6713330 ", (folder / "native.log").read_text()):
            raise ValueError(f"{design} was built with another Vivado")
        observed, explained, images = {}, {}, {}
        for case, prediction in entry["cases"].items():
            routes = route_counts(folder / f"{case}-route.rpt")
            bits = read_stream(openxc7, layout, folder / f"{case}.bit")
            images[case] = bits
            state = {key: int((key[:8], int(key[9:12]), int(key[13:])) in bits) for key in prediction["expected"]}
            for key in scope:
                group.setdefault(key, set()).add((key[:8], int(key[9:12]), int(key[13:])) in bits)
            wrong = {key: value for key, value in state.items() if value != prediction["expected"][key]}
            pips = (folder / f"{case}-pips.tsv").read_text()
            for feature in prediction["features"]:
                tile, sink, source = feature.split(".")
                if entry["arguments"][0] == "perf" and not re.search(rf"{tile}/\S*{source}->>?{sink}\n", pips):
                    raise ValueError(f"{design} {case} does not use {feature}")
            observed[case] = window(grid, entry["tiles"], bits)
            explained[case] = {key for key, value in prediction["expected"].items() if value}
            result.setdefault(design, {})[case] = {
                "features": prediction["features"], "positions_checked": len(state), "mismatches": wrong,
                "route_counts": routes,
                "artifacts_sha256": {f"{case}{suffix}": digest(folder / f"{case}{suffix}") for suffix in (".bit", ".dcp", "-pips.tsv")}}
        # On fixed routes, whatever differs between two cases must be predicted for one of them.
        if len(observed) > 1:
            base = next(iter(observed))
            for case, bits in observed.items():
                delta = {position(coord) for coord in bits ^ observed[base]}
                result[design][case]["unexplained_window_changes"] = sorted(delta - explained[case] - explained[base])
                result[design][case]["window_changes"] = len(delta)
                # The swapped routes also cross the clock tile of the I/O column. Nothing else may change.
                block = grid[f"HCLK_IOI3_X1Y{entry['tiles'][1].rsplit('Y', 1)[1]}"]["bits"]["CLB_IO_CLK"]
                first = int(block["baseaddr"], 16)
                outside = {coord for coord in images[case] ^ images[base] if position(coord) not in delta}
                stray = {coord for coord in outside if not (first <= int(coord[0], 16) < first + block["frames"]
                         and block["offset"] <= coord[1] < block["offset"] + block["words"])}
                if stray:
                    raise ValueError(f"{design} {case} changes unrelated positions {sorted(map(position, stray))[:4]}")
                result[design][case]["io_clock_tile_changes"] = len(outside)
    changed = {coordinate(key) for group in seen.values() for key, states in group.items() if len(states) == 2}
    return result, changed


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("phase", choices=("prepare", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--repository", type=Path, required=True, help="Project X-Ray database Git checkout")
    parser.add_argument("--revision", required=True, help="full commit of the database revision under test")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    expected = plan(args.repository, args.revision)
    saved = args.run / "predictions.json"
    if args.phase == "prepare":
        args.run.mkdir()
        saved.write_text(json_text(expected))
        for design, entry in expected["designs"].items():
            (args.run / design).mkdir()
            (args.run / design / "arguments").write_text(" ".join(entry["arguments"]) + "\n")
            if entry["arguments"][0] == "perf":
                (args.run / design / "cases.tsv").write_text("".join(
                    " ".join(map(str, (case, *sum(map(tuple, values["assignment"]), ())))) + "\n"
                    for case, values in entry["cases"].items()))
        return
    if json.loads(saved.read_text()) != json.loads(json_text(expected)):
        raise ValueError("The predictions differ from the database or the drivers changed")
    designs, changed = verify(args.run, args.openxc7, args.repository, expected)
    failures = {f"{design}/{case}": values["mismatches"] for design, cases in designs.items()
                for case, values in cases.items() if values["mismatches"]}
    if any(values.get("unexplained_window_changes") for cases in designs.values() for values in cases.values()):
        raise ValueError("A fixed-route comparison has unexplained changes")
    print(json_text({**TOOL, "status": "controlled-database-update-measured", "database_revision": args.revision,
                     "scope": "MMCM performance clocks of the X0 column on fixed routes, and GTP reference clock divider and "
                              "XADC activity in independent designs. Vivado bitstreams only; no open build or board check.",
                     "predictions_sha256": digest(saved), "drivers_sha256": expected["drivers_sha256"],
                     **provenance(args.openxc7, xc7target.part_yaml(args.openxc7)), "prediction_failures": failures, "designs": designs,
                     "controlled_frame_masks": compact_masks(changed)}), end="")


if __name__ == "__main__":
    main()
