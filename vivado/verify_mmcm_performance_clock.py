#!/usr/bin/env python3
"""Check inherited XC7 performance-clock mux mappings on the Basys 3."""

import argparse
import csv
import json
from pathlib import Path
import re
import subprocess

from prjxray.db import Database
from prjxray.grid_types import BlockType
from prjxray.tile_segbits import parsebit

from compare_fasm_replay import coordinate, position, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, checked_bits, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_mmcm_fractional_power import open_constraints
from verify_ram_reference import compact_masks
import xc7target


REVISION = "8a0a5e656e49d292fd845bceab11401158aa2559"
IOI_REVISION = "a90f27c1caefee5276f47440f4c730b50519a86f"
BASE_CHANNELS = {0: (2, 2), 1: (3, 3), 2: (0, 1), 3: (1, 0)}
PROFILES = {"base": (), "lo": (2, 3), "hi": (0, 1), "combined": (0, 1, 2, 3)}
CROSS_PROFILES = {"base": (), "open": (0, 2, 3), "rotated": (0, 1, 2, 3)}
CROSS_CHANNELS = {"base": BASE_CHANNELS,
                  "open": {index: (channel, channel) for index, channel in enumerate((0, 3, 1, 2))},
                  "rotated": {index: (channel, channel) for index, channel in enumerate((1, 2, 3, 0))}}
ENABLE_PROFILES = {"none": ("index < 0", ()), "first": ("index < 2", (0, 1)),
                   "second": ("index >= 2 && index < 4", (2, 3))}
DIV_INPUTS = {0: 2, 1: 3, 2: 0, 3: 1}
CMT, HCLK = "CMT_TOP_L_LOWER_B", "HCLK_CMT_L"
TILES = {0: {CMT: f"{CMT}_X106Y9", HCLK: f"{HCLK}_X106Y26"},
         1: {CMT: f"{CMT}_X106Y61", HCLK: f"{HCLK}_X106Y78"}}


def fixture(region):
    source = Path(__file__).with_name("mmcm_controls_probe.v").read_text()
    if region == 1:
        source = source.replace("wire feedback, locked;", "wire feedback, locked, buffered_input;\n"
                                "    BUFG clock_entry (.I(clk), .O(buffered_input));")
        source = source.replace(".CLKIN1(clk)", ".CLKIN1(buffered_input)").replace("MMCME2_ADV_X1Y0", "MMCME2_ADV_X1Y1")
    return source.replace(
        "        BUFG buffer (.I(raw[index]), .O(domain[index]));\n",
        '''        if (index < 4) begin : regional
            (* DONT_TOUCH = "TRUE" *) BUFR #(.BUFR_DIVIDE("BYPASS"), .SIM_DEVICE("7SERIES"))
                buffer (.I(raw[index]), .O(domain[index]), .CE(1'b1), .CLR(1'b0));
        end else begin : global
            BUFG buffer (.I(raw[index]), .O(domain[index]));
        end
''',
        1,
    )


def open_fixture():
    source = fixture(0).replace("    for (genvar index =", "    genvar index;\n    generate for (index =")
    return source.replace("    end\n    assign led", "    end endgenerate\n    assign led")


def enable_fixture(region, profile):
    condition, _ = ENABLE_PROFILES[profile]
    return fixture(region).replace("index < 4", condition)


def upstream(repository):
    tables = {}
    for tile in (CMT, HCLK):
        path = f"{xc7target.family()}/segbits_{tile.lower()}.db"
        raw = subprocess.check_output(["git", "-C", repository, "show", f"{REVISION}:{path}"], text=True)
        tables[tile] = {row[0]: row[1:] for line in raw.splitlines() if (row := line.split())}
    return tables


def ioi_mapping(repository):
    path = f"{xc7target.family()}/segbits_hclk_ioi3.db"
    raw = subprocess.check_output(["git", "-C", repository, "show", f"{IOI_REVISION}:{path}"], text=True)
    table = {row[0]: row[1:] for line in raw.splitlines() if (row := line.split())}
    path = f"{xc7target.family()}/ppips_hclk_ioi3.db"
    implicit = subprocess.check_output(["git", "-C", repository, "show", f"{IOI_REVISION}:{path}"], text=True).splitlines()
    for index in range(4):
        feature = f"HCLK_IOI3.HCLK_IOI_RCLK{index}.HCLK_IOI_IO_PLL_CLK{index}_DMUX"
        if f"{feature} always" not in implicit:
            raise ValueError(f"The regional I/O clock connection changed for {feature}")
        table[feature] = []
    return table


def regional_pips(tiles, output, channel, sink):
    return (f"{tiles[CMT]}/{CMT}.CMT_LR_LOWER_B_MMCM_CLKOUT{output}->>CMT_L_LOWER_B_CLK_PERF{channel}",
            f"{tiles[HCLK]}/{HCLK}.HCLK_CMT_MUX_MMCM_MUXED{channel}->>HCLK_CMT_MUX_PHSR_PERFCLK{sink}")


def regional_io_pips(channel, sink):
    tile = "HCLK_IOI3_X113Y26/HCLK_IOI3"
    return (f"{tile}.HCLK_IOI_IOCLK_PLL{channel}->>HCLK_IOI_IO_PLL_CLK{channel}_DMUX",
            f"{tile}.HCLK_IOI_IO_PLL_CLK{channel}_DMUX->>HCLK_IOI_RCLK{channel}",
            f"{tile}.HCLK_IOI_RCLK{channel}->>HCLK_IOI_RCLK_BEFORE_DIV{sink}")


def source_feature(pip):
    tile, kind, source, sink = re.fullmatch(r"([^/]+)/([^.]+)\.(.+?)->>(.+)", pip).groups()
    return tile, kind, f"{kind}.{sink}.{source}"


def physical_fields(pips, tables, grid):
    fields = {}
    for _, pip in sorted(pips):
        tile, kind, feature = source_feature(pip)
        window = grid.gridinfo_at_tilename(tile).bits[BlockType.CLB_IO_CLK]
        for value in tables[kind][feature]:
            minor, bit, enabled = parsebit(value)
            if not 0 <= minor < window.frames or not 0 <= bit < 32 * window.words:
                raise ValueError(f"The candidate mapping falls outside the tile at {feature}")
            coord = position((f"{window.base_address + minor:08x}", window.offset + bit // 32, bit % 32))
            if coord in fields and fields[coord] != int(enabled):
                raise ValueError(f"The clock routes have conflicting settings for {coord}")
            fields[coord] = int(enabled)
    return fields


def read_pips(run, case):
    with (run / f"{case}-pips.tsv").open() as source:
        rows = csv.DictReader(source, delimiter="\t")
        return {(int(row["clock_output"]), row["physical_pip"]) for row in rows}


def predict(run, tables, grid, tiles):
    routes = {case: {(index, pip) for index, (channel, sink) in BASE_CHANNELS.items()
                     for pip in regional_pips(tiles, index, channel ^ int(index in swaps), sink)}
              for case, swaps in PROFILES.items()}
    if not routes["base"] <= read_pips(run, "base"):
        raise ValueError("Baseline performance-channel routing differs from the measurement plan")
    active = {case: physical_fields(pips, tables, grid) for case, pips in routes.items()}
    positions = set().union(*(values.keys() for values in active.values()))
    scoped = {case: {key: values.get(key, 0) for key in sorted(positions)} for case, values in active.items()}
    deltas = {case: {key: value for key, value in values.items() if value != scoped["base"][key]}
              for case, values in scoped.items()}
    return {"part": PART, "upstream_candidate_revision": REVISION,
            "baseline_checkpoint_sha256": digest(run / "base.dcp"),
            "candidate_pips": {case: sorted(map(list, pips)) for case, pips in routes.items()},
            "expected_scoped_bits": scoped, "expected_complete_signed_delta": deltas}


def predict_cross_channels(run, tables, grid):
    routes = {case: {(index, pip) for index, (channel, sink) in profile.items()
                     for pip in (*regional_pips(TILES[0], index, channel, sink), *regional_io_pips(sink, DIV_INPUTS[index]))}
              for case, profile in CROSS_CHANNELS.items()}
    if routes["base"] != read_pips(run, "base"):
        raise ValueError("The regional I/O routes differ from the base performance-clock paths")
    active = {case: physical_fields(pips, tables, grid) for case, pips in routes.items()}
    positions = set().union(*(values.keys() for values in active.values()))
    absolute = {case: {key: values.get(key, 0) for key in positions} for case, values in active.items()}
    delta = {case: {key: value for key, value in values.items() if value != absolute["base"][key]}
             for case, values in absolute.items()}
    return {"part": PART, "upstream_clock_mux_revision": REVISION, "unchanged_ioi_revision": IOI_REVISION,
            "expected_routes": {case: sorted(map(list, pips)) for case, pips in routes.items()},
            "expected_absolute": absolute, "complete_deltas": delta}


def verify(run, plan, tables, openxc7, part_file, region, cross_channels):
    saved = run / "predictions.json"
    if json.loads(saved.read_text()) != plan:
        raise ValueError("Saved performance-clock predictions differ from the candidate mappings")
    profiles = CROSS_PROFILES if cross_channels else PROFILES
    choices = plan["expected_routes"] if cross_channels else plan["candidate_pips"]
    fields = plan["expected_absolute"] if cross_channels else plan["expected_scoped_bits"]
    deltas = plan["complete_deltas"] if cross_channels else plan["expected_complete_signed_delta"]
    baseline = read_stream(openxc7, part_file, run / "base.bit")
    base_pips = {tuple(pair) for pair in choices["base"]}
    stable = read_pips(run, "base") - base_pips
    measurements, covered, tested = {}, set(), {}
    for case, swaps in profiles.items():
        routes = {tuple(pair) for pair in choices[case]}
        if read_pips(run, case) != stable | routes:
            raise ValueError(f"The physical switch selections differ in {case}")
        status = route_counts(run / f"{case}-route.rpt")
        if status["routable nets"] != 34 + region or status.get("nets with fixed routing", 0) != len(swaps):
            raise ValueError(f"Incomplete routing controls in {case}")
        raw = run / f"{case}.bit"
        image = read_stream(openxc7, part_file, raw)
        target = {coordinate(key): value for key, value in fields[case].items()}
        checked_bits(image, target, f"absolute performance-clock fields in {case}")
        measured = changes(baseline, image)
        if to_absolute(measured) != deltas[case]:
            raise ValueError(f"Unexpected complete signed frame changes in {case}: {to_absolute(measured)}")
        covered.update(measured)
        for _, pip in routes:
            _, kind, feature = source_feature(pip)
            tested[feature] = tables[kind][feature]
        measurements[case] = {"fixed_routes": len(swaps), "checkpoint_sha256": digest(run / f"{case}.dcp"),
                              "physical_pips_sha256": digest(run / f"{case}-pips.tsv"),
                              "route_status_sha256": digest(run / f"{case}-route.rpt"),
                              "bitstream_sha256": digest(raw), "complete_signed_frame_delta": to_absolute(measured)}
    return {**TOOL, "status": "controlled-mmcm-performance-clock-verified", "site": f"MMCME2_ADV_X1Y{region}",
            "tiles": TILES[region], "scope": "Independent performance-channel swaps with the same MMCM and regional clock loads",
            "upstream_repository": "https://github.com/openXC7/prjxray-db", "upstream_revision": REVISION,
            "predictions_sha256": digest(saved), "source_sha256": digest(run / "probe.v"),
            "reproduction_drivers_sha256": {
                phase: digest(Path(__file__).with_name(f"mmcm_performance_clock_{phase}.tcl"))
                for phase in ("route", "swap", "bitstreams")},
            "source_features": tested, "verification": measurements, "controlled_frame_masks": compact_masks(covered),
            "absolute_positions_checked_per_case": len(fields["base"]), "changed_positions": len(covered)}


def verify_open(run, build, plan, evidence, tables, grid, openxc7, part_file):
    if (build / "source.v").read_text() != open_fixture() or (build / "constraints.xdc").read_text() != open_constraints():
        raise ValueError("The open regional-clock fixture differs from the measured design")
    routes = {tuple(row) for row in plan["expected_routes"]["open"] if source_feature(row[1])[1] in (CMT, HCLK)}
    requested = {f"{tile}.{source.split('.', 1)[1]}" for _, pip in routes
                 for tile, _, source in (source_feature(pip),)}
    observed = {line for line in (build / "design.fasm").read_text().splitlines()
                if ".CMT_L_LOWER_B_CLK_PERF" in line or ".HCLK_CMT_MUX_PHSR_PERFCLK" in line}
    if requested != observed:
        raise ValueError("The open clock route differs from the controlled switch selection")
    expected = physical_fields(routes, tables, grid)
    fields = {coordinate(key): value for key, value in expected.items()}
    reference = run / "open.bit"
    stream = build / "design.bit"
    checked_bits(read_stream(openxc7, part_file, reference), fields, "Vivado performance-clock muxes")
    checked_bits(read_stream(openxc7, part_file, stream), fields, "OpenXC7 performance-clock muxes")
    for payload in build.glob("encoder.*/project.bin"):
        if (payload.parent / "artifacts.sha256").is_file() and digest(payload) == digest(payload.with_name("reference.bin")):
            break
    else:
        raise ValueError("Missing the byte-exact Rust assembly for the regional-clock build")
    return {**TOOL, "status": "absolute-mmcm-performance-clock-route-match", "hardware": "pending",
            "absolute_switch_fields": expected, "open_bitstream_sha256": digest(stream),
            "vivado_bitstream_sha256": digest(reference), "rust_payload_sha256": digest(payload),
            "open_feature_ledger_sha256": digest(build / "feature-ledger.tsv"),
            "resolved_open_fasm_features": sorted(requested), "verified_region": evidence["site"]}


def enable_routes(path, region, profile):
    with path.open() as source:
        rows = list(csv.DictReader(source, delimiter="\t"))
    _, used = ENABLE_PROFILES[profile]
    buffers = {f"BUFR_X1Y{index + region * 4}" for index in used}
    drivers = {f"clocks/CLKOUT{index}" for index in used}
    if ({row["location"] for row in rows} != buffers or {row["input_driver"] for row in rows} != drivers):
        raise ValueError(f"The conditional clock loads differ in {path}")
    routes = set()
    for row in rows:
        index = int(row["input_driver"].removeprefix("clocks/CLKOUT"))
        pip = row["pip"]
        if ((pip.startswith(TILES[region][CMT] + f"/{CMT}.") and "CLK_PERF" in pip)
                or (pip.startswith(TILES[region][HCLK] + f"/{HCLK}.") and "PHSR_PERFCLK" in pip)):
            routes.add((index, pip))
    if len(routes) != 2 * len(used):
        raise ValueError(f"The expected performance-clock paths are incomplete in {path}")
    return routes


def enable_plan(run, positives, tables, grid):
    predictions = {}
    for region, positive in enumerate(positives):
        accepted = json.loads((positive / "verification.json").read_text())
        saved = positive / "predictions.json"
        if (accepted["status"] != "controlled-mmcm-performance-clock-verified"
                or accepted["predictions_sha256"] != digest(saved) or accepted["tiles"] != TILES[region]):
            raise ValueError(f"Expected the accepted four-channel route evidence in {positive}")
        absolute = json.loads(saved.read_text())["expected_scoped_bits"]
        shared = {coordinate for coordinate, value in absolute["base"].items()
                  if value and all(fields[coordinate] for fields in absolute.values())}
        on, off, cases = set(), set(), {}
        for profile in ENABLE_PROFILES:
            folder = run / f"region{region}-{profile}"
            if (folder / "probe.v").read_text() != enable_fixture(region, profile):
                raise ValueError(f"The conditional clock fixture changed in {folder}")
            path = folder / "performance-paths.tsv"
            routes = enable_routes(path, region, profile)
            active = physical_fields(routes, tables, grid)
            filled = {coord: active.get(coord, 0) for coord in shared | active.keys()}
            on.update(coord for coord in shared if filled[coord])
            off.update(coord for coord in shared if not filled[coord])
            cases[profile] = {"checkpoint_sha256": digest(folder / "perf-clock.dcp"), "routes_sha256": digest(path),
                              "selected_pips": sorted(map(list, routes)), "expected_fields": filled}
        predictions[f"region{region}"] = {"common_fields": sorted(shared), "common_mixed_positive": sorted(on),
                                          "common_mixed_negative": sorted(off), "scenarios": cases}
    return {"part": PART, "predictions": predictions}


def verify_enables(run, plan, positives, openxc7, part_file):
    path = run / "predictions.json"
    if json.loads(path.read_text()) != plan:
        raise ValueError("Saved performance-clock enable predictions differ from the routed fixtures")
    covered, results = set(), {}
    for name, region in plan["predictions"].items():
        checked = {coordinate(key) for key in region["common_fields"]}
        if set(region["common_mixed_negative"]) != set(region["common_fields"]):
            raise ValueError(f"A shared performance-clock field had no disabled control in {name}")
        source = positives[int(name[-1])]
        original = json.loads((source / "verification.json").read_text())
        for profile, item in original["verification"].items():
            path = source / f"{profile}.bit"
            if digest(path) != item["bitstream_sha256"]:
                raise ValueError(f"The original enabled reference changed in {name}/{profile}")
            checked_bits(read_stream(openxc7, part_file, path), dict.fromkeys(checked, 1), f"{name}/{profile}")
        measurements = {}
        for profile, prediction in region["scenarios"].items():
            folder = run / f"{name}-{profile}"
            route_counts(folder / "route-status.rpt")
            raw = folder / "reference.bit"
            fields = {coordinate(key): bit for key, bit in prediction["expected_fields"].items()}
            checked_bits(read_stream(openxc7, part_file, raw), fields, f"{name}/{profile} performance-clock enables")
            measurements[profile] = {"bitstream_sha256": digest(raw), "positions_checked": len(fields)}
        covered.update(checked)
        results[name] = {"positive_proof_sha256": digest(source / "verification.json"), "controls": measurements,
                         "common_fields": region["common_fields"], "common_mixed_positive": region["common_mixed_positive"]}
    return {**TOOL, "status": "controlled-mmcm-performance-clock-enables-verified",
            "scope": "Absolute performance-clock enable fields with active, mixed, and disabled regional clock loads",
            "predictions_sha256": digest(run / "predictions.json"), "sites": results, "positions_checked": len(covered),
            "controlled_frame_masks": compact_masks(covered)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "predict", "verify", "prepare-open", "verify-open",
                                          "prepare-enables", "predict-enables", "verify-enables"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--region", type=int, choices=TILES, default=0)
    parser.add_argument("--cross-channels", action="store_true")
    parser.add_argument("--build", type=Path)
    parser.add_argument("--positive-runs", type=Path, nargs=2, metavar=("LOWER", "UPPER"))
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if args.phase == "verify-open" and (not args.cross_channels or not args.build):
        parser.error("verify-open requires --cross-channels and --build")
    if args.cross_channels and args.region != 0:
        parser.error("The cross-channel fixture uses region 0")
    run = args.run
    if args.phase == "prepare-enables":
        run.mkdir()
        for region in TILES:
            for profile in ENABLE_PROFILES:
                folder = run / f"region{region}-{profile}"
                folder.mkdir()
                (folder / "probe.v").write_text(enable_fixture(region, profile))
        return
    if args.phase == "prepare":
        run.mkdir()
        (run / "probe.v").write_text(fixture(args.region))
        return
    if args.phase == "prepare-open":
        run.mkdir()
        (run / "probe.v").write_text(open_fixture())
        (run / "pins.xdc").write_text(open_constraints())
        return
    repository = args.openxc7 / "share/prjxray-db"
    artix = repository / xc7target.family()
    tables = upstream(repository)
    grid = Database(str(artix), PART).grid()
    if args.phase.endswith("-enables"):
        if not args.positive_runs:
            parser.error("Enable verification needs the two --positive-runs")
        plan = enable_plan(run, args.positive_runs, tables, grid)
        if args.phase == "predict-enables":
            with (run / "predictions.json").open("x") as output:
                output.write(json_text(plan))
        else:
            result = verify_enables(run, plan, args.positive_runs, args.openxc7, artix / PART / "part.yaml")
            print(json_text(result), end="")
        return
    if (run / "probe.v").read_text() != fixture(args.region):
        raise ValueError("The performance-clock fixture changed")
    if args.cross_channels:
        tables["HCLK_IOI3"] = ioi_mapping(repository)
        plan = predict_cross_channels(run, tables, grid)
    else:
        plan = predict(run, tables, grid, TILES[args.region])
    if args.phase == "predict":
        with (run / "predictions.json").open("x") as output:
            output.write(json_text(plan))
    else:
        result = verify(run, plan, tables, args.openxc7, artix / PART / "part.yaml", args.region, args.cross_channels)
        if args.phase == "verify-open":
            result = verify_open(run, args.build, plan, result, tables, grid, args.openxc7, artix / PART / "part.yaml")
        print(json_text(result), end="")


if __name__ == "__main__":
    main()
