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
        path = repository / f"artix7/timings/{tile}.sdf"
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--with-native", action="store_true", help="Require the slow and fast Vivado SDF exports")
    args = parser.parse_args()
    nextpnr = args.openxc7 / "src/nextpnr-xilinx"
    xray = args.openxc7 / "share/prjxray-db"
    sdf, parser_hash = nextpnr_parser(nextpnr)
    fixtures = {}
    for name, (primitive, count) in FIXTURES.items():
        folder = args.run / name
        sources = ("open", "native-slow", "native-fast") if args.with_native else ("open",)
        fixtures[name] = {source: fixture_inventory(sdf, folder / f"{source}.sdf", primitive, count)
                          for source in sources}
        if args.with_native:
            fixtures[name]["matched_configuration"] = native_configuration(folder, primitive, fixtures[name])
    result = {"part": PART, "nextpnr": revision(nextpnr), "prjxray_db": revision(xray),
              "nextpnr_sdf_parser_sha256": parser_hash, "source_tiles": source_inventory(sdf, xray),
              "fixtures": fixtures}
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
