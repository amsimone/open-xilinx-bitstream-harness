#!/usr/bin/env python3
"""Compare explicit BUFHCE settings with sealed native and open frame predictions."""

import argparse
import csv
from functools import partial
import json
from pathlib import Path
import re

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import coordinate, position, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, checked_bits, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


CONTROLS = {"base": {}, "inverted": {"IS_CE_INVERTED": 1}, "async": {"CE_TYPE": "ASYNC"},
            "init_one": {"INIT_OUT": 1}, "mixed": {"IS_CE_INVERTED": 1, "CE_TYPE": "ASYNC", "INIT_OUT": 1}}


def prepare(root, openxc7):
    database = xc7target.database(openxc7)
    grid = Database(database, PART).grid()
    source = Path(__file__).with_name("bufhce_controls_probe.v").read_text()
    for region, site, sample in (("upper", "BUFHCE_X1Y12", "SLICE_X44Y55"), ("lower", "BUFHCE_X1Y0", "SLICE_X44Y5")):
        run = root / region
        run.mkdir(parents=True)
        fixture = source.replace("BUFHCE_X1Y12", site).replace("SLICE_X44Y55", sample)
        native = run / "probe-native.v"
        native.write_text(re.sub(r', BEL = "[^"]+"', "", fixture))
        (run / "probe.v").write_text(fixture)
        controls = run / "controls.tsv"
        with controls.open("x") as stream:
            for case, settings in CONTROLS.items():
                effective = " ".join(f"{key} {value}" for key, value in settings.items())
                stream.write(f"{case}\t{effective}\n")
                directory = run / f"open-{case}"
                directory.mkdir()
                if settings:
                    values = {key: f"1'b{value}" if isinstance(value, int) else json.dumps(value)
                              for key, value in settings.items()}
                    parameters = ", ".join(f".{key}({value})" for key, value in values.items())
                    case_fixture = fixture.replace("BUFHCE regional_buffer", f"BUFHCE #({parameters}) regional_buffer")
                else:
                    case_fixture = fixture
                (directory / "probe.v").write_text(case_fixture)
        tile, = (name for name in grid.tiles() if site in grid.gridinfo_at_tilename(name).sites)
        info = grid.gridinfo_at_tilename(tile)
        window = info.bits[BlockType.CLB_IO_CLK]
        mapper = grid.get_tile_segbits_at_tilename(tile).segbits[BlockType.CLB_IO_CLK]
        fields = {}
        for name in ("IN_USE", "ZINV_CE", "INIT_OUT", "CE_TYPE.ASYNC"):
            assignment, = mapper[f"{info.tile_type}.BUFHCE.BUFHCE_X1Y0.{name}"]
            if not assignment.isset:
                raise ValueError(f"Unexpected BUFHCE coordinate polarity for {site}/{name}")
            fields[name] = position((f"{window.base_address + assignment.word_column:08x}",
                                     window.offset + assignment.word_bit // 32, assignment.word_bit % 32))
        baseline = {coordinate: int(name in ("IN_USE", "ZINV_CE")) for name, coordinate in fields.items()}
        deltas = {"base": {}, "inverted": {fields["ZINV_CE"]: 0}, "async": {fields["CE_TYPE.ASYNC"]: 1},
                  "init_one": {fields["INIT_OUT"]: 1}}
        deltas["mixed"] = deltas["inverted"] | deltas["async"] | deltas["init_one"]
        plan = {"part": PART, "site": site, "tile": tile, "mapped_fields": fields, "absolute_base": baseline,
                "complete_signed_deltas": deltas, "fixture_sha256": digest(native), "controls_sha256": digest(controls)}
        (run / "predictions.json").write_text(json_text(plan))


def verify(run, read):
    predictions = run / "predictions.json"
    plan = json.loads(predictions.read_text())
    if (plan["part"] != PART or plan["fixture_sha256"] != digest(run / "probe-native.v")
            or plan["controls_sha256"] != digest(run / "controls.tsv")):
        raise ValueError(f"The BUFHCE fixture differs from its plan in {run}")
    with (run / "settings.tsv").open() as stream:
        settings = list(csv.DictReader(stream, delimiter="\t"))
    effective = "".join(f"{row['case']}\t{row['settings']}\n" for row in settings)
    if effective != (run / "controls.tsv").read_text():
        raise ValueError(f"The effective BUFHCE attributes changed in {run}")
    counts = route_counts(run / "route-status.rpt")
    if counts["nets with routing errors"] or counts["fully routed nets"] != counts["routable nets"]:
        raise ValueError(f"Incomplete native BUFHCE routing in {run}")

    native = read(run / "reference.bit")
    base_settings = {coordinate(key): value for key, value in plan["absolute_base"].items()}
    checked_bits(native, base_settings, f"{plan['site']} native baseline")
    results = {}
    for row in settings:
        case = row["case"]
        image = run / f"{case}.bit"
        delta = to_absolute(changes(native, read(image)))
        if delta != plan["complete_signed_deltas"][case]:
            raise ValueError(f"Unexpected native frame changes in {run}/{case}: {delta}")
        results[case] = {"properties": row["settings"], "complete_signed_delta": delta,
                         "bitstream_sha256": digest(image)}

    def image(case):
        directory = Path((run / f"open-{case}/path.txt").read_text().strip())
        return directory, directory / "design.bit"

    open_ref = read(image("base")[1])
    checked_bits(open_ref, base_settings, f"{plan['site']} open baseline")
    examples = {}
    for pointer in sorted(run.glob("open-*/path.txt")):
        case = pointer.parent.name.removeprefix("open-")
        directory, path = image(case)
        frame = read(path)
        checked_bits(frame, {**base_settings, **{coordinate(key): value
                                                  for key, value in plan["complete_signed_deltas"][case].items()}}, case)
        actual = to_absolute(changes(open_ref, frame))
        if actual != plan["complete_signed_deltas"][case]:
            raise ValueError(f"Unexpected frame changes in the open {plan['site']} {case} case")
        payload, = directory.glob("encoder.*/project.bin")
        if digest(payload) != digest(payload.with_name("reference.bin")):
            raise ValueError(f"The Rust payload changed in {directory}")
        examples[case] = {"complete_signed_delta": actual, "open_bitstream_sha256": digest(path),
                          "source_sha256": digest(directory / "source.v"),
                          "rust_payload_sha256": digest(payload)}
    if not {"base", "mixed"} <= examples.keys():
        raise ValueError(f"The independent BUFHCE baseline or mixed build is missing in {run}")
    return {**plan, "native_cases": results, "open_cases": examples, "route_counts": counts,
            "checkpoint_sha256": digest(run / "reference.dcp"), "predictions_sha256": digest(predictions)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=Path, nargs="?")
    parser.add_argument("second", type=Path, nargs="?")
    parser.add_argument("--prepare", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    if args.prepare:
        if args.first or args.second:
            parser.error("--prepare requires only the new fixture directory")
        prepare(args.prepare, args.openxc7)
        return
    if not args.first or not args.second:
        parser.error("supply two native and open BUFHCE runs")
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    read = partial(read_stream, args.openxc7, part)
    measured = {result["site"]: result for result in (verify(args.first, read), verify(args.second, read))}
    if measured.keys() != {"BUFHCE_X1Y0", "BUFHCE_X1Y12"}:
        raise ValueError("Expected BUFHCE evidence across both Basys 3 clock regions")
    positions = {coordinate(key) for result in measured.values() for key in result["mapped_fields"].values()}
    proof = {**TOOL, "status": "controlled-bufhce-settings-transferred", "sites": measured,
             "scope": "Active CE, initial output and enable mode on a placed BUFHCE with fixed routing",
             "controlled_frame_masks": compact_masks(positions), "positions": len(positions)}
    print(json_text(proof), end="")


if __name__ == "__main__":
    main()
