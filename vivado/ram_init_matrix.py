#!/usr/bin/env python3
"""Extract all RAMB36E1 INIT and INITP positions from coded Vivado bitstreams."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import re

from compare_fasm_replay import route_counts
from verify_lut_sweep import decode_bits
import xc7target


PART = xc7target.PART
PROPERTIES = [f"INIT_{value:02X}" for value in range(128)] + [f"INITP_{value:02X}" for value in range(16)]
WORD_BITS = 256
INIT_BITS = len(PROPERTIES) * WORD_BITS
PLANES = INIT_BITS.bit_length()


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def patterns(seed):
    result = {"zero": [0] * len(PROPERTIES)}
    for plane in range(PLANES):
        result[f"plane_{plane:02d}"] = [
            sum(1 << bit for bit in range(WORD_BITS)
                if ((word * WORD_BITS + bit + 1) >> plane) & 1)
            for word in range(len(PROPERTIES))
        ]
    random = Random(seed)
    result["held_out"] = [random.getrandbits(WORD_BITS) for _ in PROPERTIES]
    return result


def prepare(args):
    values = patterns(args.seed)
    args.run.mkdir()
    matrix = args.run / "matrix.tsv"
    with matrix.open("x", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("case", "property", "value"))
        for name, words in values.items():
            for prop, word in zip(PROPERTIES, words):
                writer.writerow((name, prop, f"256'h{word:064x}"))
    prediction = {
        "part": PART, "checkpoint_sha256": digest(args.checkpoint),
        "matrix_sha256": digest(matrix), "seed": args.seed, "code_planes": PLANES,
        "init_bit_positions": INIT_BITS,
        "prediction": "Each configurable INIT and INITP bit has a unique nonzero signature. "
                      "All changed positions are within the site's block RAM configuration region.",
    }
    sites = args.sites.read_text().splitlines() if args.sites else [args.site]
    if not sites or len(set(sites)) != len(sites) or any(
        not site or re.fullmatch(r"RAMB36_X[0-9]+Y[0-9]+", site) is None for site in sites
    ):
        raise ValueError("Invalid RAMB36 site list")
    site_list = args.run / "sites.txt"
    site_list.write_text("\n".join(sites) + "\n")
    driver = args.run / "ram_init_sweep.tcl"
    driver.write_bytes(Path(__file__).with_name(driver.name).read_bytes())
    prediction.update(sites=sites, site_list_sha256=digest(site_list), driver_sha256=digest(driver))
    if len(sites) == 1:
        prediction["site"] = sites[0]
    (args.run / "prediction.json").write_text(json.dumps(prediction, indent=2) + "\n")


def verify(args):
    run = args.run
    prediction = json.loads((run / "prediction.json").read_text())
    if (prediction["part"] != PART or prediction["checkpoint_sha256"] != digest(args.checkpoint)
            or prediction["matrix_sha256"] != digest(run / "matrix.tsv")
            or prediction["driver_sha256"] != digest(run / "ram_init_sweep.tcl")):
        raise ValueError("The checkpoint, sweep driver or matrix differs from the recorded prediction")
    if not prediction.get("site"):
        raise ValueError("The extraction verifier requires a single RAMB36 site")
    routes = route_counts(run / "route-status.rpt")
    part = xc7target.database(args.openxc7) / PART / "part.yaml"
    bitread = args.openxc7 / "bin/bitread"
    raw_hashes = {}

    def load(case):
        artifact = run / f"{case}.bit"
        raw_hashes[case] = digest(artifact)
        return decode_bits(bitread, part, artifact)

    baseline = load("zero")
    roles = {}
    for plane in range(PLANES):
        current = load(f"plane_{plane:02d}")
        if baseline - current:
            raise ValueError(f"Plane {plane} cleared a bit absent from the zero INIT masks")
        for coord in current - baseline:
            if int(coord[0], 16) >> 23 != 1:
                raise ValueError(f"Plane {plane} changed a non-RAM configuration bit at {coord}")
            roles[coord] = roles.get(coord, 0) | (1 << plane)
    if len(roles) != INIT_BITS or set(roles.values()) != set(range(1, INIT_BITS + 1)):
        raise ValueError(f"Expected {INIT_BITS} unique INIT signatures, recovered {len(set(roles.values()))}")

    held_out_words = patterns(prediction["seed"])["held_out"]
    expected = baseline | {
        coord for coord, label in roles.items()
        if (held_out_words[(label - 1) // WORD_BITS] >> ((label - 1) % WORD_BITS)) & 1
    }
    observed = load("held_out")
    if observed != expected:
        raise ValueError(f"Held-out comparison differs at {len(expected ^ observed)} frame positions")

    mapping = run / "init-coordinate-map.tsv"
    with mapping.open("w", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("property", "bit", "frame", "word", "frame_bit"))
        for coord, label in sorted(roles.items(), key=lambda item: item[1]):
            prop, bit = divmod(label - 1, WORD_BITS)
            writer.writerow((PROPERTIES[prop], bit, *coord))
    report = {
        **prediction,
        "scope": "All RAMB36E1 INIT and INITP bits at the nominated site, with placement and routing fixed",
        "vivado": "2026.2", "vivado_build": "6713330", "routes": routes,
        "confirmed_positions": len(roles), "held_out_set_positions": len(expected - baseline),
        "held_out_result": "exact-decoded-frame-data-match",
        "frame_decoder_part_yaml_sha256": digest(part), "mapping_sha256": digest(mapping),
        "bitstreams_sha256": raw_hashes,
    }
    (run / "verification.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"Verified {len(roles)} unique INIT positions and all decoded frame data in the held-out bitstream")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(required=True)
    prepare_cli = subparsers.add_parser("prepare")
    prepare_cli.add_argument("run", type=Path)
    prepare_cli.add_argument("checkpoint", type=Path)
    locations = prepare_cli.add_mutually_exclusive_group(required=True)
    locations.add_argument("--site")
    locations.add_argument("--sites", type=Path)
    prepare_cli.add_argument("--seed", type=int, default=1)
    prepare_cli.set_defaults(action=prepare)
    verify_cli = subparsers.add_parser("verify")
    verify_cli.add_argument("run", type=Path)
    verify_cli.add_argument("checkpoint", type=Path)
    verify_cli.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    verify_cli.set_defaults(action=verify)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
