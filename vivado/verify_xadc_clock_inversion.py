#!/usr/bin/env python3
"""Check an XADC clock inversion while holding placement and routing fixed."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from compare_fasm_replay import coordinate, route_counts
from lut_bank import PART, digest
from slicem_wide_ram import TOOL, json_text, read_stream
from verify_io_differential_slots import changes, to_absolute
from verify_ram_reference import compact_masks
from verify_xadc_init import REVISION, SITE, monitor_database, monitor_position
import xc7target


def predict(run, repository, pin, baseline):
    fields, window = monitor_database(repository)
    feature = f"MONITOR_BOT.XADC.ZINV_{pin}"
    token = fields[feature]
    position = monitor_position(window, token)
    if coordinate(position) not in baseline:
        raise ValueError(f"Expected the non-inverted {pin} on the baseline route")
    rows = [("case", "site", f"IS_{pin}_INVERTED"), ("base", SITE, "1'b0"), ("inverted", SITE, "1'b1")]
    controls = "".join("\t".join(row) + "\n" for row in rows)
    return controls, {**TOOL, "candidate_revision": REVISION, "feature": feature, "feature_token": token,
                      "controls_sha256": sha256(controls.encode()).hexdigest(),
                      "baseline_bitstream_sha256": digest(run / "reference.bit"),
                      "signed_delta": {"base": {}, "inverted": {position: 0}}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("predict", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--pin", choices=("DCLK", "CONVSTCLK"), default="DCLK")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    run = args.run
    repository = args.openxc7 / "share/prjxray-db"
    part = repository / xc7target.family() / PART / "part.yaml"
    baseline = read_stream(args.openxc7, part, run / "reference.bit")
    controls, expected = predict(run, repository, args.pin, baseline)
    sealed = run / "predictions.json"
    matrix = run / "controls.tsv"
    if args.phase == "predict":
        with matrix.open("x") as output:
            output.write(controls)
        with sealed.open("x") as output:
            output.write(json_text(expected))
        return
    if (json.loads(sealed.read_text()) != expected or matrix.read_text() != controls
            or (run / "sweep/settings.tsv").read_text() != controls):
        raise ValueError("The XADC inversion settings differ from the sealed plan")
    cases, covered = {}, set()
    for case, prediction in expected["signed_delta"].items():
        stream = run / "sweep" / f"{case}.bit"
        measured = changes(baseline, read_stream(args.openxc7, part, stream))
        if to_absolute(measured) != prediction:
            raise ValueError(f"Unexpected XADC {args.pin} frame changes in {case}: {to_absolute(measured)}")
        covered.update(measured)
        cases[case] = {"bitstream_sha256": digest(stream), "complete_signed_delta": prediction}
    result = {**expected, "status": "controlled-xadc-clock-inversion-verified", "cases": cases,
              "scope": "XADC clock inversion with constant placement, internal routing, and port connections",
              "controlled_frame_masks": compact_masks(covered), "predictions_sha256": digest(sealed),
              "route_counts": route_counts(run / "route-status.rpt"),
              "reference_checkpoint_sha256": digest(run / "reference.dcp"),
              "native_route_driver_sha256": digest(Path(__file__).with_name("sweep_hardblock_attributes.tcl")),
              "verifier_sha256": digest(Path(__file__))}
    print(json_text(result), end="")


if __name__ == "__main__":
    main()
