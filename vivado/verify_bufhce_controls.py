#!/usr/bin/env python3
"""Compare explicit BUFHCE settings with sealed native and open frame predictions."""

import argparse
import csv
from functools import partial
import json
from pathlib import Path

from compare_fasm_replay import coordinate, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, checked_bits, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks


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
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    part = args.openxc7 / "share/prjxray-db/artix7" / PART / "part.yaml"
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
