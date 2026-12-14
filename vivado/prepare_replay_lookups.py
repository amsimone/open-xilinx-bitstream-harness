#!/usr/bin/env python3
"""Use cached exact cell names for eligible constraints in a flat replay."""

import argparse
from pathlib import Path
import re


LOOKUP = re.compile(r"\[(get_cells|get_pins) \*([A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)?)\]")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("constraints", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    text = LOOKUP.sub(r"[replay_exact_\1 \2]", args.constraints.read_text())
    with args.output.open("x") as stream:
        stream.write(text)


if __name__ == "__main__":
    main()
