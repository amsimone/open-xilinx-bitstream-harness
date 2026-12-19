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


OVERRIDES = HARNESS / "openxc7/part-overrides"


def database(openxc7, part=None):
    """The Project X-Ray database root for the part's family.

    A part with files in openxc7/part-overrides/<family>/<part>/ gets an overlay root under runs/: symlinks
    to the pinned family database, with the override files in place of that part's own (see the README there).
    """
    part = part or PART
    root = Path(openxc7) / "share/prjxray-db" / family(part)
    if not (OVERRIDES / family(part) / part).is_dir():
        return root
    return _overlay(root.resolve(), OVERRIDES / family(part))


def _overlay(root, overrides):
    import hashlib
    import shutil
    import tempfile

    digest = hashlib.sha256(str(root).encode())
    for path in sorted(overrides.rglob("*")):
        if path.is_file():
            digest.update(str(path.relative_to(overrides)).encode() + b"\0" + path.read_bytes())
    family_name = overrides.name
    overlay = HARNESS / "runs/prjxray-overlay" / digest.hexdigest()[:16] / family_name
    overlay.parent.mkdir(parents=True, exist_ok=True)
    # Scripts record the database revision with `git -C <database> rev-parse HEAD`: point the overlay at the
    # pinned database's git directory, so they record its commit and not the harness's.
    marker = overlay.parent / ".git"
    if not marker.exists():
        import subprocess

        gitdir = subprocess.check_output(["git", "-C", root, "rev-parse", "--absolute-git-dir"], text=True).strip()
        staged = marker.with_name(f".git.{os.getpid()}")
        staged.write_text(f"gitdir: {gitdir}\n")
        staged.rename(marker)
    if overlay.is_dir():
        return overlay
    staging = Path(tempfile.mkdtemp(dir=overlay.parent, prefix=f".{family_name}."))
    for entry in root.iterdir():
        replaced = overrides / entry.name
        if replaced.is_dir():
            (staging / entry.name).mkdir()
            for item in entry.iterdir():
                (staging / entry.name / item.name).symlink_to(item)
            for item in replaced.iterdir():
                target = staging / entry.name / item.name
                target.unlink(missing_ok=True)
                shutil.copyfile(item, target)
        else:
            (staging / entry.name).symlink_to(entry)
    try:
        staging.rename(overlay)
    except OSError:  # another process built it first
        shutil.rmtree(staging)
    return overlay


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
