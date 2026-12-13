#!/usr/bin/env python3
"""Verify the scoped registered DSP timing records emitted by nextpnr."""

import argparse
import json
from pathlib import Path
import sys

from prjxray_corrections import digest


DSP_TYPE = "DSP48E1_DSP48E1"
CLOCK_TO_P = "bel_d_dsp48e1_clk_p_preg_1"


def dsp_cells(parser, path):
    sdf = parser.parse_sexpr_file(path)
    if ["".join(row[1:]) for row in sdf[1:] if row[0] == "TIMESCALE"] != ["1ps"]:
        raise ValueError(f"Expected a picosecond nextpnr SDF in {path}")
    return {row[2][1]: row[3:] for row in sdf[1:] if row[0] == "CELL" and row[1][1] == DSP_TYPE}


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


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("original", type=Path)
    cli.add_argument("candidate", type=Path)
    cli.add_argument("native_speed_models", type=Path)
    cli.add_argument("--nextpnr-source", type=Path, default=Path.home() / "openxc7/src/nextpnr-xilinx")
    args = cli.parse_args()
    sys.path.insert(0, str(args.nextpnr_source / "xilinx/python"))
    import parse_sdf

    print(json.dumps(verify(parse_sdf, args.original, args.candidate, args.native_speed_models), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
