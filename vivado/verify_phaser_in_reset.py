#!/usr/bin/env python3
"""Verify the PHASER_IN reset inversion and its independence from fine delay."""

import argparse
import csv
from functools import partial
import json
from pathlib import Path

from compare_fasm_replay import coordinate, position, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
import xc7target


CASES = {
    "base": (0, False),
    "reset": (0, True),
    "fine17": (17, False),
    "fine42": (42, False),
    "fine57": (57, False),
    "mixed23": (23, True),
}


def measure(folder, reference, site, read):
    with (folder / "settings.tsv").open() as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    settings = {row["case"]: (int(row["FINE_DELAY"]), row["IS_RST_INVERTED"], row["site"]) for row in rows}
    if (len(rows) != len(CASES)
            or settings != {key: (delay, f"1'b{int(reset)}", site) for key, (delay, reset) in CASES.items()}
            or (folder / "controls.tsv").read_bytes() != (folder / "settings.tsv").read_bytes()):
        raise ValueError(f"Unexpected PHASER_IN settings in {folder}")
    base = read(reference / "reference.bit")
    result = {}
    for row in rows:
        label = row["case"]
        path = folder / f"{label}.bit"
        result[label] = {"settings": row, "complete_signed_delta": to_absolute(changes(base, read(path))),
                         "bitstream_sha256": digest(path)}
    if result["base"]["complete_signed_delta"]:
        raise ValueError(f"The baseline frame data changed in {folder}")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("lower_reference", type=Path)
    parser.add_argument("upper_reference", type=Path)
    parser.add_argument("fine_delay_evidence", type=Path)
    parser.add_argument("--predict", action="store_true")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    read = partial(read_stream, args.openxc7, part)
    evidence = json.loads(args.fine_delay_evidence.read_text())
    if evidence["part"] != PART:
        raise ValueError("Fine delay evidence uses a different device")
    fine_bits = {}
    for bit in range(6):
        (key, value), = evidence["pilot_fields"][f"fine_{bit}"].items()
        if value != 1:
            raise ValueError("The fine delay model is not a positive binary encoding")
        frame, word, index = coordinate(key)
        fine_bits[bit] = position((frame, word - 7, index))

    lower = measure(args.run / "lower", args.lower_reference, "PHASER_IN_PHY_X1Y0", read)
    reset_position, = lower["reset"]["complete_signed_delta"]
    if reset_position in fine_bits.values() or lower["reset"]["complete_signed_delta"][reset_position] != 1:
        raise ValueError("Reset inversion did not independently set a data bit")
    predicted = {}
    for case, (delay, reset) in CASES.items():
        expected = {key: 1 for bit, key in fine_bits.items() if delay & (1 << bit)}
        if reset:
            expected[reset_position] = 1
        if expected != lower[case]["complete_signed_delta"]:
            raise ValueError(f"Unexpected signed frame changes in the lower {case} case")
        predicted[case] = {}
        for key, value in expected.items():
            frame, word, bit = coordinate(key)
            predicted[case][position((f"{int(frame, 16) - 0x00400000:08x}", word, bit))] = value

    plan = {**TOOL, "lower": lower, "predicted_upper_signed_delta": predicted,
            "fine_delay_evidence_sha256": digest(args.fine_delay_evidence),
            "lower_checkpoint_sha256": digest(args.lower_reference / "reference.dcp"),
            "upper_checkpoint_sha256": digest(args.upper_reference / "reference.dcp"),
            "upper_controls_sha256": digest(args.run / "upper/controls.tsv"),
            "lower_controlled_reset_position": reset_position}
    sealed = args.run / "predictions.json"
    if args.predict:
        with sealed.open("x") as stream:
            stream.write(json_text(plan))
        return
    if plan != json.loads(sealed.read_text()):
        raise ValueError("The lower cases do not reproduce the sealed prediction")
    upper = measure(args.run / "upper", args.upper_reference, "PHASER_IN_PHY_X1Y4", read)
    if {case: row["complete_signed_delta"] for case, row in upper.items()} != predicted:
        raise ValueError("The complete upper signed frame changes do not match the sealed prediction")
    upper_position, = predicted["reset"]
    counts = [route_counts(reference / "route-status.rpt")
              for reference in (args.lower_reference, args.upper_reference)]
    if any(count["nets with routing errors"] or count["fully routed nets"] != count["routable nets"]
           for count in counts):
        raise ValueError("A PHASER_IN reference contains incomplete routing")
    result = {**plan, "upper": upper, "upper_controlled_reset_position": upper_position,
              "controlled_frame_masks": compact_masks(map(coordinate, (reset_position, upper_position))),
              "status": "controlled-phaser-in-reset-inversion-transferred", "predictions_sha256": digest(sealed),
              "lower_route_counts": counts[0], "upper_route_counts": counts[1]}
    print(json_text(result), end="")


if __name__ == "__main__":
    main()
