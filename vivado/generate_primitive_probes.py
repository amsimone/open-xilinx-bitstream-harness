#!/usr/bin/env python3
"""Generate one design per 7-series primitive from Vivado's own unisim library, for account_set_positions.py.

Variant 0 keeps every default. Later variants draw parameters from the legal values in the library source and random
pin inversions and initial contents. The seed and choices are saved with each design; combinations that Vivado's
rule checks reject are reported by the build, not hidden.
"""

import argparse
import json
from pathlib import Path
import random
import re

FABRIC = """RAMB36E1 RAMB18E1 FIFO36E1 FIFO18E1 DSP48E1 MMCME2_ADV PLLE2_ADV BSCANE2 CAPTUREE2 DNA_PORT EFUSE_USR FRAME_ECCE2
ICAPE2 STARTUPE2 USR_ACCESSE2 XADC PCIE_2_1 BUFGCTRL BUFHCE BUFR SRLC32E SRL16E RAM32M RAM64M RAM128X1D RAM256X1S RAM64X1D RAM32X1S
CARRY4 LDCE LDPE FDCE FDPE FDRE FDSE CFGLUT5 LUT6_2 IDELAYCTRL IN_FIFO OUT_FIFO PHY_CONTROL""".split()
# Pins that only dedicated cascade or test connections reach.
SKIP = re.compile(r"^(ACIN|BCIN|PCIN|CARRYCASCIN|MULTSIGNIN|CASCADE\w*|SHIFTIN\d|OFB|DDLY|TEST\w*|PMV\w*|DRPCLK_NONE)$")
CLOCK = re.compile(r"(CLK|^C$|^G$|^WCLK|^I[01]$)")
# Parameters whose values are tied to other settings, handled by the defaults.
KEEP = re.compile(r"(LOC|SIM_|FILE|JTAG_CHAIN|DISABLE_JTAG|PERIOD|CLKIN|REF_JITTER|ALMOST|FIFO_MODE|PROG_USR|DATA_WIDTH|READ_WIDTH|WRITE_WIDTH|"
                  r"RAM_MODE|RAM_EXTENSION|INPUT$|CLK\w*_(DIVIDE|MULT|PHASE|DUTY)|DIVCLK|CASC|EN_SYN|FIRST_WORD|SS_|EN_ECC|DEVICE_ID)")


# Values the rule checks need, sites that the placer does not choose, and pins that must stay tied or open.
BASE = {"MMCME2_ADV": {"CLKIN1_PERIOD": "10.0", "CLKIN2_PERIOD": "10.0", "CLKFBOUT_MULT_F": "10.0"},
        "PLLE2_ADV": {"CLKIN1_PERIOD": "10.0", "CLKIN2_PERIOD": "10.0", "CLKFBOUT_MULT": "10"},
        "DSP48E1": {"USE_PATTERN_DETECT": '"PATDET"'}}
SITES = {"IDELAYCTRL": "IDELAYCTRL_X1Y0", "PHY_CONTROL": "PHY_CONTROL_X1Y0"}
OPEN = {"XADC": re.compile(r"^(VP|VN|VAUXP|VAUXN)$"), "PHY_CONTROL": re.compile(r"^(MEMREFCLK|SYNCIN|PLLLOCK|REFDLLLOCK)$")}


def stub_ports(stubs, name):
    """Ports as Vivado synthesis declares them."""
    text = re.search(rf"^module {name}\b.*?^endmodule", stubs.read_text(), re.S | re.M).group()
    ports = []
    for direction, high, low, names in re.findall(r"^\s*(input|output|inout)\s*(?:\[(\d+):(\d+)\])?\s*([^;\n]+)", text, re.M):
        for port in re.findall(r"\w+", re.sub(r"\(\*.*?\*\)", "", names)):
            if port not in ("input", "output", "inout", "wire", "reg"):
                ports.append((direction, port, int(high) - int(low) + 1 if high else 1))
    return list(dict.fromkeys(ports))


def parse(library, name):
    text = re.sub(r"//.*", "", (library / f"{name}.v").read_text())
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"`ifdef XIL_TIMING.*?`endif", "", text, flags=re.S)
    text = text[re.search(rf"\bmodule\s+{name}\b", text).start():]
    header = text[:text.index(");") + 2] if re.search(r"\)\s*\(", text[:text.index(";")]) else text[:20000]
    ports, parameters = [], {}
    for direction, high, low, names in re.findall(
            r"\b(input|output|inout)\s+(?:wire\s+|reg\s+|tri[01]\s+)?(?:\[(\d+):(\d+)\]\s*)?([\w\s,]+?)(?=[;)]|,\s*(?:input|output|inout)|,\s*$|\Z)", header, re.M):
        for port in re.split(r"[,\s]+", names.strip()):
            if port:
                ports.append((direction, port, int(high) - int(low) + 1 if high else 1))
    for kind, names in re.findall(r"\bparameter\s+((?:integer|real|\[\d+:\d+\])\s+)?(\w+\s*=[^,;)]+)", text):
        key, value = map(str.strip, names.split("=", 1))
        parameters.setdefault(key, (kind.strip(), value))
    legal = {}
    for key, values in re.findall(r"The [Aa]ttribute (\w+) on \w+ instance %m is set to %\w+\.\s+Legal values for this attribute are ([^\"]*?)\.?\"", (library / f"{name}.v").read_text()):
        legal[key] = values
    return list(dict.fromkeys(ports)), parameters, legal


def choose(generator, parameters, legal):
    chosen = {}
    for key, (kind, default) in parameters.items():
        if KEEP.search(key) or key in ("IS_D_INVERTED", "IS_R_INVERTED", "IS_S_INVERTED", "IS_CLR_INVERTED", "IS_PRE_INVERTED"):
            continue
        width = re.match(r"\[(\d+):(\d+)\]", kind)
        if re.match(r"IS_\w+_INVERTED$", key) or (width and re.match(r"(INIT|SRVAL|MASK$|PATTERN$)", key)):
            size = int(width[1]) - int(width[2]) + 1 if width else 1
            chosen[key] = f"{size}'h{generator.getrandbits(size):x}"
        elif '"' in default and key in legal:
            options = [word for word in re.split(r"[,\s]+(?:or\s+|and\s+)?", legal[key]) if re.fullmatch(r"[A-Z][A-Z0-9_]*", word) and word not in ("OR", "AND")]
            if options:
                chosen[key] = f'"{generator.choice(options)}"'
        elif kind == "integer" and re.search(r"REG$|INIT_OUT|_REG$", key) and re.search(r"\b0\b.*\b1\b", legal.get(key, "0 1")):
            chosen[key] = str(generator.choice((0, 1)))
    return chosen


def design(name, ports, settings):
    connections, wires, sinks, bits = [], [], [], 0
    for direction, port, width in ports:
        if direction == "input":
            if SKIP.search(port) or (name in OPEN and OPEN[name].search(port)):
                continue
            if CLOCK.search(port) and width == 1:
                connections.append(f".{port}(clock)")
            else:
                connections.append(f".{port}(state[{bits} +: {width}])")
                bits += width
        elif direction == "output" and not re.search(r"^(ACOUT|BCOUT|PCOUT|CARRYCASCOUT|MULTSIGNOUT|CASCADEOUT\w*)$", port):
            wires.append(f"    wire [{width - 1}:0] out_{port};")
            connections.append(f".{port}(out_{port})")
            sinks.append(f"out_{port}")
    parameters = ", ".join(f".{key}({value})" for key, value in settings.items())
    total = sum(width for direction, port, width in ports if f"out_{port}" in sinks) or 1
    return f"""module probe(input wire clk, input wire data, output wire led);
    wire clock;
    BUFG global_clock (.I(clk), .O(clock));
    (* DONT_TOUCH = "TRUE" *) reg [{max(bits, 2) - 1}:0] state = 0;
    always @(posedge clock) state <= {{state[{max(bits, 2) - 2}:0], data}};
{chr(10).join(wires)}
    (* DONT_TOUCH = "TRUE"{f', LOC = "{SITES[name]}"' if name in SITES else ""} *) {name} {f"#({parameters}) " if parameters else ""}target ({", ".join(connections)});
    reg [{total - 1}:0] capture = 0;
    always @(posedge clock) capture <= {{{", ".join(sinks) or "1'b0"}}} ^ {{capture, capture[{total - 1}]}};
    reg result = 0;
    always @(posedge clock) result <= ^capture;
    assign led = result;
endmodule
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("library", type=Path, help="Vivado data/verilog/src/unisims")
    parser.add_argument("stubs", type=Path, help="Vivado data/verilog/src/unisim_comp.v")
    parser.add_argument("run", type=Path)
    parser.add_argument("--variants", type=int, default=2)
    parser.add_argument("--primitives", nargs="+", default=FABRIC)
    args = parser.parse_args()
    args.run.mkdir(exist_ok=True)
    for name in args.primitives:
        _, parameters, legal = parse(args.library, name)
        ports = stub_ports(args.stubs, name)
        for variant in range(args.variants):
            settings = (choose(random.Random(f"{name}-{variant}"), parameters, legal) if variant else {}) | BASE.get(name, {})
            folder = args.run / f"{name}-{variant}"
            folder.mkdir()
            (folder / "probe.v").write_text(design(name, ports, settings))
            (folder / "choices.json").write_text(json.dumps({"primitive": name, "variant": variant, "settings": settings}, indent=2) + "\n")


if __name__ == "__main__":
    main()
