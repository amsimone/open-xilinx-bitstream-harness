#!/usr/bin/env python3
"""Cross-check registered DSP timing against a fresh native speed-model dump."""

import argparse
import importlib.util
import json
from pathlib import Path

from fixed_route_timing import picoseconds
from prjxray_corrections import digest


CLOCK_TO_P = "bel_d_dsp48e1_clk_p_preg_1"
CORNERS = ("fast", "slow")
INPUTS = (("A", "A[29:0]"), ("B", "B[17:0]"))


def input_model(port, depth, check):
    pin = port.lower()
    return f"bel_d_dsp48e1_{pin}_clk_{pin}_input_direct_{pin}reg_{depth}_{check}"


def extract(dump, parser_path):
    spec = importlib.util.spec_from_file_location("xray_tim2json", parser_path)
    parser = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(parser)
    names = {CLOCK_TO_P} | {input_model(port, depth, check) for port, _ in INPUTS
                            for depth in (1, 2) for check in ("setup", "hold")}
    values = {}
    for tile, _, _, model, timing in parser.parse_raw_timing(dump):
        model = model.split(":", 1)[0]
        if tile != "DSP_L" or model not in names:
            continue
        fields = dict(timing)
        corners = {corner: [picoseconds(fields[f"{corner.upper()}_{bound}"]) for bound in ("MIN", "MAX")]
                   for corner in CORNERS}
        if model in values and values[model] != corners:
            raise ValueError(f"Repeated speed model has different values for {model}")
        values[model] = corners
    if values.keys() != names:
        raise ValueError(f"Missing native registered DSP models: {sorted(names - values.keys())}")
    return values


def compare(fixture, values):
    inputs, outputs = [], []
    for name, cell in fixture["cells"].items():
        params = cell["parameters"]
        for port, bus in INPUTS:
            depth = int(params[f"{port}REG"])
            if depth not in (1, 2) or params[f"{port}_INPUT"] != "DIRECT":
                continue
            setup, hold = (values[input_model(port, depth, check)] for check in ("setup", "hold"))
            for corner in CORNERS:
                for edge in ("posedge", "negedge"):
                    (row,) = (arc for arc in fixture["corners"][corner][name]
                              if arc[:3] == ["SETUPHOLD", [edge, bus], ["posedge", "CLK"]])
                    if [row[3][0], row[3][2]] != setup[corner] or row[4][2] != hold[corner][1]:
                        raise ValueError(f"Native timing differs for {name} {port} {corner} {edge}")
            inputs.append({"cell": name, "port": port, "stages": depth})
        if params["PREG"] == "1":
            for corner in CORNERS:
                (row,) = (arc for arc in fixture["corners"][corner][name] if arc[:3] == ["IOPATH", "CLK", "P[47:0]"])
                if any([edge[0], edge[2]] != values[CLOCK_TO_P][corner] for edge in row[3:]):
                    raise ValueError(f"Native clock-to-P timing differs for {name} {corner}")
            outputs.append(name)
    return {"registered_input_checks": inputs, "registered_p_delays": outputs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("timing_dump", type=Path)
    parser.add_argument("observations", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    fuzzer = args.openxc7 / "src/prjxray/fuzzers/007-timing/bel/tim2json.py"
    record = json.loads(args.observations.read_text())
    values = extract(args.timing_dump, fuzzer)
    result = {"part": record["part"], "vivado": record["vivado"], "vivado_build": record["vivado_build"],
              "status": "native-registered-dsp-speed-models-crosschecked", "tile_type": "DSP_L", "units": "ps",
              "timing_dump_sha256": digest(args.timing_dump), "reference_sha256": digest(args.observations),
              "parser_sha256": digest(fuzzer), "models": values, **compare(record["fixtures"]["dsp"], values)}
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
