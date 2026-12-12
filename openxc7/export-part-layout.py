#!/usr/bin/env python3
"""Translate a Project X-Ray part geometry to explicit Series-7 FAR ranges."""

import argparse
from pathlib import Path

from part_layout import read_part_layout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("part_yaml", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    idcode, ranges = read_part_layout(args.part_yaml)
    with args.output.open("x") as output:
        output.write(f"idcode {idcode:08x}\n")
        for address, length in ranges:
            output.write(f"{address:08x} {length}\n")


if __name__ == "__main__":
    main()
