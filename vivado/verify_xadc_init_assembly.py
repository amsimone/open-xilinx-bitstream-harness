#!/usr/bin/env python3
"""Assemble both Basys 3 XADC register banks and compare with native fields."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from prjxray.db import Database
from prjxray.grid_types import BlockType

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "openxc7"))

from compare_fasm_replay import coordinate
from prjxray_corrections import PART, digest, populate_overlay
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_xadc_init import SITE
import xc7target


TILE = "MONITOR_BOT_X46Y79"
BANKS = {"config": range(0x40, 0x50), "threshold": range(0x50, 0x60)}
TABLE = "segbits_monitor_bot.db"


def bank_fields(definitions, native_images):
    active, base, observed, sources = {}, set(), {}, {}
    for (bank, registers), image in zip(BANKS.items(), native_images, strict=True):
        path = definitions / f"basys3-xadc-init-{bank}-words.json"
        model = json.loads(path.read_text())
        check = model["cases"]["heldout"]
        expected = {f"INIT_{register:02X}[{bit}]" for register in registers for bit in range(16)}
        if (model["part"] != PART or model["status"] != "controlled-xadc-init-verified"
                or model["field_positions"].keys() != expected or check["bitstream_sha256"] != digest(image)):
            raise ValueError(f"Unexpected definition or held-out native image for {bank}")
        fields = {field: coordinate(coord) for field, coord in model["field_positions"].items()}
        defaults = set(map(coordinate, model.get("baseline_ones", [])))
        delta = {coordinate(coord): value for coord, value in check["changed_positions"].items()}
        if (defaults | delta.keys()) - set(fields.values()):
            raise ValueError(f"Measured XADC settings extend beyond the {bank} register bank")
        base.update(defaults)
        observed[bank] = (set(fields.values()), (defaults - delta.keys()) | {p for p, v in delta.items() if v})
        active.update(fields)
        sources[path.name] = digest(path)
    if len(set(active.values())) != 512:
        raise ValueError("Overlapping XADC initialization fields")
    return active, base, observed, sources


def assemble(run, tool, part, overlay, label, fields, positions):
    fasm, frames, image = (run / f"{label}.{suffix}" for suffix in ("fasm", "frames", "bit"))
    fasm.write_text("".join(f"{TILE}.XADC.{name}\n" for name, coord in sorted(fields.items()) if coord in positions))
    with frames.open("wb") as output, (run / f"{label}-assembly.log").open("wb") as log:
        subprocess.run([tool / "bin/fasm2frames", "--part", PART, "--db-root", overlay, fasm],
                       stdout=output, stderr=log, check=True)
    subprocess.run([tool / "bin/xc7frames2bit", "--part_file", part, "--part_name", PART,
                    "--frm_file", frames, "--output_file", image], check=True)
    return image


def verify(run, tool, definitions, native_images):
    fields, base, banks, sources = bank_fields(definitions, native_images)
    heldout = set().union(*(expected for _, expected in banks.values()))
    database = xc7target.database(tool)
    part = database / PART / "part.yaml"
    monitor = Database(database, PART).grid().gridinfo_at_tilename(TILE)
    if monitor.sites.get(SITE) != "XADC":
        raise ValueError(f"Unexpected XADC site in {TILE}")
    window = monitor.bits[BlockType.CLB_IO_CLK]
    table = []
    for field, (frame, word, bit) in sorted(fields.items()):
        minor, offset = int(frame, 16) - window.base_address, word - window.offset
        if not (0 <= minor < window.frames and 0 <= offset < window.words and 0 <= bit < 32):
            raise ValueError(f"XADC initialization field falls outside the tile window: {field}")
        table.append(f"MONITOR_BOT.XADC.{field} {minor:02d}_{32 * offset + bit}\n")
    run.mkdir(parents=True)
    overlay = run / "artix7"
    overlay.mkdir()
    populate_overlay(database, overlay, {}, {TABLE})
    (overlay / TABLE).write_text("".join(table))
    predicted = to_absolute(changes(base, heldout))
    (run / "predictions.json").write_text(json_text(predicted))
    base_image = assemble(run, tool, part, overlay, "base", fields, base)
    heldout_image = assemble(run, tool, part, overlay, "heldout", fields, heldout)
    initial, actual = (read_stream(tool, part, image) for image in (base_image, heldout_image))
    if set(fields.values()) & initial != base or to_absolute(changes(initial, actual)) != predicted:
        raise ValueError("The complete XADC register frame change differs from the prediction")
    for (bank, (physical, expected)), image in zip(banks.items(), native_images, strict=True):
        native = read_stream(tool, part, image)
        if actual & physical != expected or native & physical != expected:
            raise ValueError(f"Absolute XADC {bank} fields differ in the open and native images")
    return {
        **TOOL, "status": "xadc-init-frame-assembly-matches-native-fields",
        "scope": "Isolated INIT_40 through INIT_5F assembly and complete signed delta",
        "positions_checked": len(fields), "signed_delta_positions": len(predicted),
        "field_definitions_sha256": sources, "predictions_sha256": digest(run / "predictions.json"),
        "segbits_sha256": digest(overlay / TABLE), "verifier_sha256": digest(Path(__file__)),
        "native_bitstreams_sha256": {bank: digest(path) for bank, path in zip(BANKS, native_images, strict=True)},
        "open_bitstreams_sha256": {file.stem: digest(file) for file in (base_image, heldout_image)},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("definitions", type=Path)
    parser.add_argument("native", nargs=2, type=Path, metavar="NATIVE_HELDOUT")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    print(json_text(verify(args.run, args.openxc7, args.definitions, args.native)), end="")


if __name__ == "__main__":
    main()
