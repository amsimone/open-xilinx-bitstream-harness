"""Target part selection shared by the harness scripts.

Set XC7_PART to the exact 7-series part, for example xc7z020clg400-1. The default is
the Basys 3 part, so existing Basys 3 commands behave as before. Scripts that read an
open build should prefer the part recorded in its build.tsv (see run_part).
Board pin assignments live in boards/<board>.json.
"""

import json
import os
from pathlib import Path

DEFAULT_PART = "xc7a35tcpg236-1"
FAMILIES = {"xc7a": "artix7", "xc7z": "zynq7", "xc7k": "kintex7", "xc7s": "spartan7", "xc7v": "virtex7"}
PART = os.environ.get("XC7_PART", DEFAULT_PART)
HARNESS = Path(__file__).resolve().parent.parent


def family(part=None):
    part = part or PART
    try:
        return FAMILIES[part[:4]]
    except KeyError:
        raise ValueError(f"No Project X-Ray family for part {part}") from None


def database(openxc7, part=None):
    """The Project X-Ray database root for the part's family."""
    return Path(openxc7) / "share/prjxray-db" / family(part)


def part_yaml(openxc7, part=None):
    part = part or PART
    return database(openxc7, part) / part / "part.yaml"


def _mapping(path, key, field):
    """Read one field from a flat two-level Project X-Ray mapping file without PyYAML."""
    current = None
    for line in path.read_text().splitlines():
        if not line or line.lstrip().startswith("#"):
            continue
        if not line[0].isspace():
            current = line.rstrip(":").strip("'\"")
        elif current == key and line.strip().startswith(f"{field}:"):
            return line.split(":", 1)[1].strip().strip("'\"")
    raise ValueError(f"{key} has no {field} in {path}")


def device(openxc7, part=None):
    """The device name of the part, such as xc7a35t for xc7a35tcpg236-1."""
    part = part or PART
    return _mapping(database(openxc7, part) / "mapping/parts.yaml", part, "device")


def fabric(openxc7, part=None):
    """The fabric directory holding the tile grid, such as xc7a50t for the xc7a35t device."""
    return _mapping(database(openxc7, part) / "mapping/devices.yaml", device(openxc7, part), "fabric")


def tilegrid(openxc7, part=None):
    return database(openxc7, part) / fabric(openxc7, part) / "tilegrid.json"


def chipdb(openxc7, part=None):
    return Path(openxc7) / "share/nextpnr/xilinx-chipdb" / f"{part or PART}.bin"


def frame_count(part_yaml_path):
    """The number of configuration frames the part file declares (5,408 on the Basys 3)."""
    import sys

    sys.path.insert(0, str(HARNESS / "openxc7"))
    from part_layout import read_part_layout

    return sum(count for _, count in read_part_layout(Path(part_yaml_path))[1])


def run_part(run):
    """The part recorded by openxc7/run-build.sh in an open build directory."""
    for line in (Path(run) / "build.tsv").read_text().splitlines():
        key, _, value = line.partition("\t")
        if key == "part":
            return value
    raise ValueError(f"{run}/build.tsv records no part")


def board(name):
    """A board record from boards/<name>.json: part, package pins and I/O standards."""
    return json.loads((HARNESS / "boards" / f"{name}.json").read_text())


def main():
    """Shell access: xc7target.py family|database|part-yaml|chipdb|device|fabric|tilegrid [part] (OPENXC7 sets the toolchain)."""
    import sys

    openxc7 = Path(os.environ.get("OPENXC7", Path.home() / "openxc7"))
    query, part = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else PART)
    answers = {
        "family": lambda: family(part),
        "database": lambda: database(openxc7, part),
        "part-yaml": lambda: part_yaml(openxc7, part),
        "chipdb": lambda: chipdb(openxc7, part),
        "device": lambda: device(openxc7, part),
        "fabric": lambda: fabric(openxc7, part),
        "tilegrid": lambda: tilegrid(openxc7, part),
    }
    if query not in answers:
        raise SystemExit(f"Usage: {sys.argv[0]} {'|'.join(answers)} [part]")
    print(answers[query]())


if __name__ == "__main__":
    main()
