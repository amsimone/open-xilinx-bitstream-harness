#!/usr/bin/env python3
"""Generate independent 128-lane groups for dense Basys 3 routing checks."""

import argparse
from pathlib import Path
from random import Random
import re


def source(groups, seed, tap_seed=None):
    template = Path(__file__).with_name("basys3-routing-probe.v").read_text()
    group_size = 128
    width = groups * group_size
    init = Random(seed).getrandbits(width)
    template = template.replace("localparam LANES = 256;",
                                f"localparam LANES = {width};\n    localparam GROUP = {group_size};")
    template = re.sub("256'h[0-9a-f]+", f"{width}'h{init:0{width // 4}x}", template)
    template = template.replace("begin : lanes", "begin : lanes\n            localparam FIRST = lane / GROUP * GROUP;"
                                "\n            localparam LOCAL = lane % GROUP;")
    taps = r"state\[\((lane[^)]*)\) % LANES\]"
    if tap_seed is None:
        template = re.sub(taps, lambda match: f"state[FIRST + ({match[1].replace('lane', 'LOCAL')}) % GROUP]", template)
    else:
        generator = Random(tap_seed)
        count = len(re.findall(taps, template))
        multipliers = generator.sample(range(1, group_size, 2), count)
        offsets = generator.sample(range(1, group_size), count)
        edges = iter(zip(multipliers, offsets))

        def replace_tap(_):
            scale, offset = next(edges)
            return f"state[FIRST + (LOCAL * {scale} + {offset}) % GROUP]"

        template = re.sub(taps, replace_tap, template)
    start = template.index("    assign led =")
    end = template.index(";", start) + 1
    outputs = [" ^ ".join(f"state[{index + group * group_size}]" for group in range(groups))
               for index in (0, 17, 59, 101)]
    return template[:start] + "    assign led = {\n        " + ",\n        ".join(outputs) + "\n    };" + template[end:]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--groups", type=int, default=6)
    parser.add_argument("--seed", type=int, default=670019)
    parser.add_argument("--tap-seed", type=int, help="Vary the connections inside each routing group")
    args = parser.parse_args()
    if args.groups < 1:
        parser.error("at least one routing group is required")
    with args.output.open("x") as stream:
        stream.write(source(args.groups, args.seed, args.tap_seed))


if __name__ == "__main__":
    main()
