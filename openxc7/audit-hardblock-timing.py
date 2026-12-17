#!/usr/bin/env python3
"""Measure hard-block timing records available to the pinned Basys 3 toolchain."""

import argparse
from collections import Counter
import csv
import importlib.util
import json
from pathlib import Path
import subprocess

from prjxray_corrections import PART, digest
import xc7target


FIXTURES = {"dsp": ("DSP48E1", 4), "ram": ("RAMB36E1", 1)}
SOURCE_TILES = ("CLBLL_L", "CLBLM_R", "BRAM_L", "BRAM_R", "DSP_L", "DSP_R")
DELAY_RECORDS = {"IOPATH", "INTERCONNECT", "PORT", "DEVICE"}
DSP_DEFAULTS = {"A_INPUT": "DIRECT", "B_INPUT": "DIRECT", "USE_MULT": "MULTIPLY"}


def revision(repository):
    return subprocess.check_output(["git", "-C", repository, "rev-parse", "HEAD"], text=True).strip()


def nextpnr_parser(repository):
    path = repository / "xilinx/python/parse_sdf.py"
    spec = importlib.util.spec_from_file_location("nextpnr_sdf", path)
    parser = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(parser)
    return parser, digest(path)


def cells(parser, path):
    data = parser.parse_sexpr_file(path)
    if data[0] != "DELAYFILE":
        raise ValueError(f"Expected an SDF delay file at {path}")
    return [row for row in data[1:] if row[0] == "CELL"]


def delays(tree):
    if tree and isinstance(tree[0], str) and tree[0] in DELAY_RECORDS:
        yield tree[0]
        return
    for entry in tree:
        if isinstance(entry, list):
            yield from delays(entry)


def records(cell):
    counts = Counter()
    for section in cell[3:]:
        if section[0] == "DELAY":
            counts.update(delays(section))
        elif section[0] == "TIMINGCHECK":
            counts.update(item[0] for item in section[1:])
    return counts


def source_inventory(parser, repository):
    inventory = {}
    for tile in SOURCE_TILES:
        path = repository / xc7target.family() / "timings" / f"{tile}.sdf"
        published = cells(parser, path)
        raw = sum((records(cell) for cell in published), Counter())
        imported = parser.parse_sdf_file(path).cells.values()
        parsed = Counter(type(entry).__name__ for cell in imported for entry in cell.entries)
        inventory[tile] = {"sdf_sha256": digest(path), "variants": len(published), "records": raw,
                           "imported_cell_records": parsed}
    return inventory


def fixture_inventory(parser, path, primitive, count):
    matching = [cell for cell in cells(parser, path)
                if cell[1][1] in (primitive, f"{primitive}_{primitive}")]
    instances = {cell[2][1]: records(cell) for cell in matching}
    if len(matching) != count or len(instances) != count:
        raise ValueError(f"Expected {count} unique {primitive} instances in {path}")
    return {"sdf_sha256": digest(path), "instances": instances}


def native_configuration(folder, primitive, fixture):
    path = folder / "native-cells.tsv"
    with path.open() as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    routed = folder / "routed.json"
    (module,) = json.loads(routed.read_text())["modules"].values()
    native_names = {row["cell"] for row in rows}
    if any(native_names != fixture[corner]["instances"].keys() for corner in ("native-slow", "native-fast")):
        raise ValueError(f"Native timing exports and cell inventory differ at {folder}")
    effective = {}
    for row in rows:
        name = row["cell"].replace("/", ".")
        other = module["cells"][name]
        if (name not in fixture["open"]["instances"] or row["ref"] != primitive
                or other["type"] != f"{primitive}_{primitive}"
                or other["attributes"]["NEXTPNR_BEL"].split("/", 1)[0] != row["site"]):
            raise ValueError(f"The open and native {primitive} placements differ at {name}")
        parameters = dict(value.split("=", 1) for value in row["registered_fields"].split(","))
        defaults = DSP_DEFAULTS if primitive == "DSP48E1" else {}
        for key, value in parameters.items():
            read = other["parameters"].get(key, defaults.get(key))
            if read in ("TRUE", "FALSE"):
                read = str(int(read == "TRUE"))
            elif read and set(read) <= {"0", "1"}:
                read = str(int(read, 2))
            if value != read:
                raise ValueError(f"The effective {key} differs at {name}: {value} versus {read}")
        effective[name] = {"site": row["site"], "parameters": parameters}
    return {"native_inventory_sha256": digest(path), "open_routed_sha256": digest(routed), "placements": effective}


def native_measurements(parser, path, primitive, recorded):
    tree = parser.parse_sexpr_file(path)
    if [row for row in tree if row[0] == "TIMESCALE"] != [["TIMESCALE", "1ps"]]:
        raise ValueError(f"Expected picosecond timing values in {path}")
    measurements = {}
    for cell in tree[1:]:
        if cell[0] != "CELL" or cell[1][1] != primitive:
            continue
        name = cell[2][1]
        rows = []
        for section in cell[3:]:
            if section[0] == "DELAY" and section[1][0] == "ABSOLUTE":
                tuples = section[1][1:]
            elif section[0] == "TIMINGCHECK":
                tuples = section[1:]
            else:
                raise ValueError(f"Unexpected timing section for {name} in {path}")
            for kind, source, sink, (first,), (second,) in tuples:
                if kind not in ("IOPATH", "SETUPHOLD"):
                    raise ValueError(f"Unsupported timing record {kind} for {name} in {path}")
                values = [[float(value) for value in field.split(":")] for field in (first, second)]
                if any(len(field) != 3 for field in values):
                    raise ValueError(f"Expected minimum, typical and maximum timing values for {name} in {path}")
                rows.append([kind, source, sink, *values])
        if Counter(row[0] for row in rows) != recorded["instances"][name]:
            raise ValueError(f"Timing records were lost for {name} in {path}")
        measurements[name.replace("/", ".")] = rows
    return measurements


def xray_dsp_comparison(parser, repository, dsp):
    path = repository / xc7target.family() / "timings/DSP_L.sdf"
    types = {cell[1][1]: cell[3:] for cell in cells(parser, path)}
    placed = dsp["matched_configuration"]["placements"]
    native = dsp["measurements_ps"]
    checks, propagation = [], []
    for name, settings in placed.items():
        parameters = settings["parameters"]
        for port, width in (("A", 30), ("B", 18)):
            depth = parameters[f"{port}REG"]
            if depth not in ("1", "2") or parameters[f"{port}_INPUT"] != "DIRECT":
                continue
            variant = f"DSP48E1_{port}REG_{depth}_{port}_INPUT_DIRECT"
            (section,) = types[variant]
            source = {kind: [round(float(value) * 1000) for value in delay.split("::")]
                      for kind, pin, clock, (delay,) in section[1:]
                      if pin == port and clock == ["posedge", "CLK"]}
            port_edge = ["posedge", f"{port}[{width - 1}:0]"]
            (measured,) = (row for row in native["slow"][name]
                           if row[:3] == ["SETUPHOLD", port_edge, ["posedge", "CLK"]])
            setup, hold = measured[3:]
            if source["SETUP"] != [setup[0], setup[2]] or source["HOLD"][1] != hold[2]:
                raise ValueError(f"The inherited DSP setup range or hold upper endpoint differs at {name}/{port}")
            checks.append({"cell": name, "port": port, "source_variant": variant,
                           "slow_setup_range_ps": source["SETUP"], "slow_hold_upper_ps": source["HOLD"][1],
                           "source_slow_hold_lower_ps": source["HOLD"][0], "vivado_slow_hold_lower_ps": hold[0]})
        if parameters["PREG"] == "1":
            variant = "DSP48E1_PREG_1"
            (delay,) = (arc for section in types[variant] if section[0] == "DELAY"
                        for arc in section[1][1:] if arc[:3] == ["IOPATH", "CLK", "P"])
            # The X-Ray exporter writes the fast corner first and the slow corner second.
            tested = {}
            for corner, (bounds,) in zip(("fast", "slow"), delay[3:], strict=True):
                predicted = [round(float(value) * 1000) for value in bounds.split("::")]
                (measured,) = (row for row in native[corner][name] if row[:3] == ["IOPATH", "CLK", "P[47:0]"])
                if any([group[0], group[2]] != predicted for group in measured[3:]):
                    raise ValueError(f"The inherited DSP clock-to-P range differs at {name}/{corner}")
                tested[corner] = predicted
            propagation.append({"cell": name, "source_variant": variant, "clock_to_p_range_ps": tested})
    return {"source_sdf_sha256": digest(path), "registered_ab_checks": checks, "registered_p_delays": propagation}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--with-native", action="store_true", help="Require the slow and fast Vivado SDF exports")
    parser.add_argument("--measurements", action="store_true", help="Export the matched native cell timing values")
    args = parser.parse_args()
    nextpnr = args.openxc7 / "src/nextpnr-xilinx"
    xray = args.openxc7 / "share/prjxray-db"
    sdf, parser_hash = nextpnr_parser(nextpnr)
    fixtures = {}
    for name, (primitive, count) in FIXTURES.items():
        folder = args.run / name
        sources = ("open", "native-slow", "native-fast") if args.with_native or args.measurements else ("open",)
        fixtures[name] = {source: fixture_inventory(sdf, folder / f"{source}.sdf", primitive, count)
                          for source in sources}
        if args.with_native or args.measurements:
            fixtures[name]["matched_configuration"] = native_configuration(folder, primitive, fixtures[name])
        if args.measurements:
            fixtures[name]["measurements_ps"] = {
                corner: native_measurements(sdf, folder / f"native-{corner}.sdf", primitive, fixtures[name][f"native-{corner}"])
                for corner in ("slow", "fast")
            }
    result = {"part": PART, "nextpnr": revision(nextpnr), "prjxray_db": revision(xray),
              "nextpnr_sdf_parser_sha256": parser_hash, "source_tiles": source_inventory(sdf, xray),
              "fixtures": fixtures}
    if args.measurements:
        result["dsp_source_comparison"] = xray_dsp_comparison(sdf, xray, fixtures["dsp"])
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
