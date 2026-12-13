#!/usr/bin/env python3
"""Verify the scoped registered DSP timing records emitted by nextpnr."""

import argparse
import csv
import json
from pathlib import Path
import sys

from prjxray_corrections import digest


DSP_TYPE = "DSP48E1_DSP48E1"
CLOCK_TO_P = "bel_d_dsp48e1_clk_p_preg_1"


def dsp_cells(parser, path, kind=DSP_TYPE):
    sdf = parser.parse_sexpr_file(path)
    if ["".join(row[1:]) for row in sdf[1:] if row[0] == "TIMESCALE"] != ["1ps"]:
        raise ValueError(f"Expected a picosecond SDF in {path}")
    return {row[2][1].replace("/", "."): row[3:] for row in sdf[1:] if row[0] == "CELL" and row[1][1] == kind}


def verify(parser, original, candidate, reference):
    base_sdf, new_sdf = (folder / "open.sdf" for folder in (original, candidate))
    old, new = (dsp_cells(parser, path) for path in (base_sdf, new_sdf))
    if old.keys() != new.keys() or any(old.values()):
        raise ValueError("Expected the same DSP instances and a baseline without primitive timing records")
    routed = candidate / "routed.json"
    (top,) = json.loads(routed.read_text())["modules"].values()
    speed = json.loads(reference.read_text())["models"]
    records = {}
    for instance, groups in new.items():
        if not groups:
            continue
        params = top["cells"][instance]["parameters"]
        if int(params["PREG"], 2) != 1:
            raise ValueError(f"Unexpected DSP output register configuration in {instance}")
        inputs, outputs = set(), set()
        for group in groups:
            if group[0] == "DELAY" and group[1][0] == "ABSOLUTE":
                for kind, source, target, *edges in group[1][1:]:
                    expected = [speed[CLOCK_TO_P]["fast"][0], speed[CLOCK_TO_P]["slow"][1]]
                    if kind != "IOPATH" or source != "CLK" or not target.startswith("P"):
                        raise ValueError(f"Unexpected DSP propagation record at {instance}/{target}")
                    if any([float(v) for v in edge[0].split(":")[::2]] != expected for edge in edges):
                        raise ValueError(f"DSP clock-to-output range differs at {instance}/{target}")
                    outputs.add(target)
            elif group[0] == "TIMINGCHECK":
                for kind, data, clock, setup, hold in group[1:]:
                    port = data[1][0].lower()
                    depth = int(params[port.upper() + "REG"], 2)
                    timing = f"bel_d_dsp48e1_{port}_clk_{port}_input_direct_{port}reg_{depth}"
                    if kind != "SETUPHOLD" or clock != ["posedge", "CLK"] or port not in ("a", "b"):
                        raise ValueError(f"Unexpected DSP timing check at {instance}/{data}")
                    for check, measured in (("setup", setup), ("hold", hold)):
                        expected = speed[f"{timing}_{check}"]["slow"][1]
                        if float(measured[0].split(":")[2]) != expected:
                            raise ValueError(f"DSP {check} magnitude differs at {instance}/{data}")
                    inputs.add(data[1])
            else:
                raise ValueError(f"Unexpected DSP timing section in {instance}")
        if not inputs or not outputs:
            raise ValueError(f"The scoped DSP clocking model is incomplete at {instance}")
        records[instance] = {"inputs": sorted(inputs), "outputs": sorted(outputs)}
    if not records:
        raise ValueError("The candidate did not export any registered DSP timings")
    return {"registered_dsp": records, "baseline_timed_clocks": json.loads((original / "timing.json").read_text())["fmax"],
            "candidate_timed_clocks": json.loads((candidate / "timing.json").read_text())["fmax"],
            "baseline_sdf_sha256": digest(base_sdf), "candidate_sdf_sha256": digest(new_sdf),
            "native_speed_models_sha256": digest(reference)}


def verify_native(parser, candidate, native, reference, runtime):
    instance, = runtime["registered_dsp"]
    top, = json.loads((candidate / "routed.json").read_text())["modules"].values()
    placed = top["cells"][instance]
    placement = placed["attributes"]["NEXTPNR_BEL"].split("/", 1)[0]
    inventory = native / "native-cells.tsv"
    with inventory.open() as stream:
        row, = csv.DictReader(stream, delimiter="\t")
    if row["cell"].replace("/", ".") != instance or row["site"] != placement or row["ref"] != "DSP48E1":
        raise ValueError("The native and open registered DSP placements differ")
    params = dict(pair.split("=", 1) for pair in row["registered_fields"].split(","))
    for key in ("AREG", "BREG", "MREG", "PREG"):
        if int(params[key]) != int(placed["parameters"][key], 2):
            raise ValueError(f"The native and open registered DSP settings differ at {key}")

    speed = json.loads(reference.read_text())["models"]
    source_hashes = {}
    for corner in ("fast", "slow"):
        path = native / f"native-{corner}.sdf"
        source_hashes[corner] = digest(path)
        groups = dsp_cells(parser, path, kind="DSP48E1")[instance]
        delay, = (row[3:] for group in groups if group[0] == "DELAY" for row in group[1][1:]
                  if row[:3] == ["IOPATH", "CLK", "P[47:0]"])
        if any([float(value) for value in edge[0].split(":")[::2]] != speed[CLOCK_TO_P][corner] for edge in delay):
            raise ValueError(f"The native {corner} registered DSP output model differs")
        for port, width in (("A", 30), ("B", 18)):
            pin = port.lower()
            model = f"bel_d_dsp48e1_{pin}_clk_{pin}_input_direct_{pin}reg_{params[port + 'REG']}"
            for edge in ("posedge", "negedge"):
                setuphold = ["SETUPHOLD", [edge, f"{port}[{width - 1}:0]"], ["posedge", "CLK"]]
                (setup, hold), = (row[3:] for group in groups if group[0] == "TIMINGCHECK" for row in group[1:]
                                  if row[:3] == setuphold)
                if ([float(value) for value in setup[0].split(":")[::2]] != speed[f"{model}_setup"][corner]
                        or float(hold[0].split(":")[2]) != speed[f"{model}_hold"][corner][1]):
                    raise ValueError(f"The native {corner} registered DSP input model differs at {port}")
    paths = native / "native-paths.tsv"
    with paths.open() as stream:
        path_data = list(csv.DictReader(stream, delimiter="\t"))
    if len(path_data) != 6 or {(row["path"], row["check"]) for row in path_data} != {
            (path, check) for path in ("input_a", "input_b", "output_p") for check in ("setup", "hold")}:
        raise ValueError("Expected native setup and hold for all three registered DSP paths")
    open_endpoints = {}
    for label, port, direction in (("input_a", "A0", "output"), ("input_b", "B0", "output"),
                                   ("output_p", "P0", "input")):
        net, = placed["connections"][port]
        (name, kind), = [(name, cell["type"]) for name, cell in top["cells"].items()
                         for pin, signals in cell["connections"].items()
                         if net in signals and cell["port_directions"][pin] == direction]
        open_endpoints[label] = {"cell": name, "type": kind}
    return {"instance": instance, "site": placement, "sdf_sha256": source_hashes,
            "native_inventory_sha256": digest(inventory), "native_paths_sha256": digest(paths),
            "native_paths": path_data, "open_path_endpoints": open_endpoints,
            "scope": "Matched primitive timing at the same DSP site with separate routing"}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("original", type=Path)
    cli.add_argument("candidate", type=Path)
    cli.add_argument("native_speed_models", type=Path)
    cli.add_argument("--native", type=Path)
    cli.add_argument("--nextpnr-source", type=Path, default=Path.home() / "openxc7/src/nextpnr-xilinx")
    args = cli.parse_args()
    sys.path.insert(0, str(args.nextpnr_source / "xilinx/python"))
    import parse_sdf

    result = verify(parse_sdf, args.original, args.candidate, args.native_speed_models)
    if args.native:
        result["native"] = verify_native(parse_sdf, args.candidate, args.native, args.native_speed_models, result)
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
