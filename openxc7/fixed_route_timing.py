"""Read common timing quantities from fixed-route nextpnr and Vivado experiments."""

import re


DELAY_LINE = re.compile(r"\((IOPATH|INTERCONNECT)\s+([^ ()]+)\s+([^ ()]+)\s+\(\s*([^ ()]+)\s*\)"
                        r"\s+\(\s*([^ ()]+)\s*\)\)")
DATA_PATH = re.compile(r"Data Path Delay:\s+([\d.]+)ns\s+\(logic ([\d.]+)ns.*?route ([\d.]+)ns")


def sdf_delays(path):
    """Read the unconditional scalar IOPATH and INTERCONNECT lines from these STA exports."""
    text = path.read_text()
    if not re.search(r"\(TIMESCALE\s+1\s*ps\s*\)", text):
        raise ValueError(f"Expected a picosecond SDF export in {path}")
    delays = {}
    instance = ""
    for line in text.splitlines():
        line = line.strip()
        if (match := re.fullmatch(r"\(INSTANCE\s*([^ ()]*)\)", line)):
            instance = match[1]
        elif (match := DELAY_LINE.fullmatch(line)):
            kind, start, end, rise, fall = match.groups()
            key = (instance if kind == "IOPATH" else "", start, end)
            if key in delays:
                raise ValueError(f"Duplicate delay arc {key} in {path}")
            delays[key] = [[float(value) for value in edge.split(":")] for edge in (rise, fall)]
    return delays


def picoseconds(value):
    return round(float(value) * 1000)


def reference_delays(content, lut_pin, check):
    (total, logic, route), = DATA_PATH.findall(content)
    arcs = {"launch_clock_to_q": "Prop_fdre_C_Q", "lut_input_to_output": f"Prop_lut6_{lut_pin}_O",
            "capture_constraint": f"{check.capitalize()}_fdre_C_D"}
    result = {name: picoseconds(value) for name, value in zip(("data", "logic", "routing"), (total, logic, route))}
    for name, arc in arcs.items():
        value, = re.findall(rf"\({arc}\)\s+(-?[\d.]+)\s", content)
        result[name] = picoseconds(value)
    skew, = re.findall(r"Clock Path Skew:\s+(-?[\d.]+)ns", content)
    result["clock_path_skew"] = picoseconds(skew)
    return result
