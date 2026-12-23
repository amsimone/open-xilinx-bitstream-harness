#!/usr/bin/env python3
"""Measure the presence bits of both ICAPE2 sites and check them in independent designs.

The controls add one ICAPE2 to a routed baseline (icap_site_controls.tcl). predict saves the extracted fields and
the expected state of each held-out design. The held-out designs come from verify_config_center.fixture, built with
hardblock_probe.tcl, basys3.xdc and top cfg_center_probe.
"""

import argparse
import json
import struct
from pathlib import Path

from compare_fasm_replay import coordinate, position, route_counts
from slicem_wide_ram import PART, TOOL, checked_bits, digest, json_text, read_stream
from verify_config_center import DNA, ICAP, TILE, WIDTH8, WIDTH16, fixture
from verify_io_differential_slots import changes
from verify_ram_reference import compact_masks
import xc7target

HERE = Path(__file__).resolve().parent
SITES = ("ICAP_X0Y0", "ICAP_X0Y1")
WIDTHS = {"X32": None, "X16": WIDTH16, "X8": WIDTH8}
# The configuration center's own frames: minors 26 and up of its column hold no interconnect bits.
FRAMES = {f"{0x00400900 + minor:08x}" for minor in range(26, 30)}
HELD_OUT = {"none": (None, "X32", False)} | {
    f"{site}-{width}{'-dna' if dna else ''}": (site, width, dna)
    for site in SITES for width, dna in (("X32", False), ("X16", True), ("X8", False))}
DRIVERS = ("icap_site_controls.tcl", "verify_icap_sites.py", "verify_config_center.py", "hardblock_probe.tcl", "basys3.xdc")
DNA_FIELDS = "basys3-config-center.json"


def control_register(path):
    """The CTL0 value a bitstream writes, with its mask bits, from the configuration packets."""
    data = path.read_bytes()
    start = data.index(bytes.fromhex("aa995566")) + 4
    words = struct.unpack(f">{(len(data) - start) // 4}I", data[start:start + (len(data) - start) // 4 * 4])
    index, register, values = 0, None, []
    while index < len(words):
        header, index = words[index], index + 1
        if header >> 29 == 1:
            register, count = header >> 13 & 0x3FFF, header & 0x7FF
        elif header >> 29 == 2:
            count = header & 0x7FFFFFF
        else:
            continue
        if header >> 27 & 3 == 2:
            if register == 5:
                values += words[index:index + count]
            index += count
    if len(set(values)) != 1:
        raise ValueError(f"Expected one CTL0 value in {path}, got {values}")
    return f"{values[0]:08x}"


def provenance(openxc7, layout):
    return {"frame_decoder_part_yaml_sha256": digest(layout), "bitread_sha256": digest(openxc7 / "bin/bitread")}


def source(site, width, dna):
    text = fixture(tuple(feature for feature, used in ((ICAP, site), (DNA, dna)) if used))
    return text.replace('LOC = "ICAP_X0Y0"', f'LOC = "{site}"').replace('ICAP_WIDTH("X32")', f'ICAP_WIDTH("{width}")')


def center(bits):
    return {coord: value for coord, value in bits.items() if coord[0] in FRAMES}


def extract(controls, openxc7, layout, definitions):
    base = read_stream(openxc7, layout, controls / "base.bit")
    route_counts(controls / "base-route.rpt")
    presence, widths = {}, {}
    for site in SITES:
        route_counts(controls / f"{site}-route.rpt")
        images = {width: read_stream(openxc7, layout, controls / f"{site}-{width}.bit") for width in WIDTHS}
        presence[site] = center(changes(base, images["X32"]))
        for width, feature in WIDTHS.items():
            if feature:
                # The three widths share one routed checkpoint, so this is the whole device's change.
                delta = changes(images["X32"], images[width])
                if widths.setdefault(feature, delta) != delta:
                    raise ValueError(f"{feature} depends on the site")
    fields = {f"{site}.{ICAP}": values for site, values in presence.items()} | widths
    record = json.loads((definitions / f"devices/{PART}" / DNA_FIELDS).read_text())["source_fields"]
    fields[DNA] = {coordinate(key): 1 for key in record[DNA]}
    if any(len(values) != 3 or set(values.values()) != {1} or not set(coord[0] for coord in values) <= FRAMES
           for values in fields.values()) or len(set().union(*fields.values())) != 3 * len(fields):
        raise ValueError(f"Expected three separate set positions per control, got {fields}")
    return {name: sorted(map(position, values)) for name, values in fields.items()}


def plan(controls, openxc7, layout, definitions):
    fields = extract(controls, openxc7, layout, definitions)
    scope = set().union(*fields.values())
    cases = {}
    for name, (site, width, dna) in HELD_OUT.items():
        active = ([f"{site}.{ICAP}"] if site else []) + ([WIDTHS[width]] if WIDTHS[width] else []) + ([DNA] if dna else [])
        expected = set().union(*(fields[feature] for feature in active)) if active else set()
        cases[name] = {key: int(key in expected) for key in sorted(scope)}
    registers = {None: control_register(controls / "base.bit")}
    for site in SITES:
        registers[site], = {control_register(controls / f"{site}-{width}.bit") for width in WIDTHS}
    return {"part": PART, "tile": TILE, "source_fields": fields, "cases": cases,
            "control_register_0": {name: registers[site] for name, (site, _, _) in HELD_OUT.items()},
            "drivers_sha256": {name: digest(HERE / name) for name in DRIVERS}}


def verify(run, controls, openxc7, layout, saved):
    images, proofs = {}, {}
    for name, (site, width, dna) in HELD_OUT.items():
        folder = run / name
        if (folder / "probe.v").read_text() != source(site, width, dna) or "SW Build 6713330 " not in (folder / "native.log").read_text():
            raise ValueError(f"The held-out design changed in {name}")
        images[name] = read_stream(openxc7, layout, folder / "reference.bit")
        checked_bits(images[name], {coordinate(key): value for key, value in saved["cases"][name].items()}, name)
        # Nothing else in the configuration center's own frames may change.
        delta = {position(key): value for key, value in center(changes(images["none"], images[name])).items()}
        if delta != {key: value for key, value in saved["cases"][name].items() if value}:
            raise ValueError(f"Unexplained configuration center changes in {name}: {delta}")
        if control_register(folder / "reference.bit") != saved["control_register_0"][name]:
            raise ValueError(f"CTL0 differs in {name}")
        proofs[name] = {"control_register_0": saved["control_register_0"][name], "site": site, "width": width if site else None, "dna": dna,
                        "set_positions": sorted(delta), "route_counts": route_counts(folder / "route-status.rpt"),
                        "artifacts_sha256": {key: digest(folder / key) for key in ("probe.v", "reference.dcp", "reference.bit")}}
    masks = {coordinate(key) for name, keys in saved["source_fields"].items() if name != DNA for key in keys}
    return {**TOOL, "status": "controlled-icap-sites-verified", "tile": TILE, "source_fields": saved["source_fields"],
            **provenance(openxc7, layout),
            "control_register_note": "Vivado sets CTL0 bit 30 for ICAP_X0Y0. The frame positions alone do not select that site.",
            "scope": "ICAPE2 presence at ICAP_X0Y0 and ICAP_X0Y1, and the width fields the sites share. DNA_PORT fields come from "
                     + DNA_FIELDS + ". Vivado bitstreams only; no open build or board check.",
            "predictions_sha256": digest(run / "predictions.json"), "drivers_sha256": saved["drivers_sha256"],
            "held_out_cases": proofs,
            "control_bitstreams_sha256": {path.name: digest(path) for path in sorted(controls.glob("*.bit"))},
            "controlled_frame_masks": compact_masks(masks)}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("phase", choices=("predict", "verify"))
    parser.add_argument("run", type=Path)
    parser.add_argument("--controls", type=Path, required=True)
    parser.add_argument("--definitions", type=Path, default=HERE.parent.parent / "open-xilinx-bitstream-definitions")
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    layout = xc7target.part_yaml(args.openxc7)
    expected = plan(args.controls, args.openxc7, layout, args.definitions)
    if args.phase == "predict":
        args.run.mkdir()
        (args.run / "predictions.json").write_text(json_text(expected))
        for name, case in HELD_OUT.items():
            (args.run / name).mkdir()
            (args.run / name / "probe.v").write_text(source(*case))
        return
    if json.loads((args.run / "predictions.json").read_text()) != expected:
        raise ValueError("The saved predictions differ from the controls")
    print(json_text(verify(args.run, args.controls, args.openxc7, layout, expected)), end="")


if __name__ == "__main__":
    main()
