#!/usr/bin/env python3
"""Predict or verify fixed-route Artix-7 differential input bitstream changes."""

import argparse
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from compare_fasm_replay import route_counts
from verify_lut_sweep import decode_bits
from verify_ram_reference import digest
import xc7target


PART = xc7target.PART
BIAS = {"38_90": 1, "39_37": 1}
FULL_POWER = {"38_44": 1, "39_83": 1}
TMDS = {"38_40": 0, "39_87": 0}
PAIR_TILES = {
    "bias-pilot": ("LIOB33_X0Y19",),
    "bias-non-dqs": ("LIOB33_X0Y11",),
    "bias-transfer": ("LIOB33_X0Y31", "RIOB33_X43Y43"),
    "tmds-pilot": ("LIOB33_X0Y11",),
    "tmds-transfer": ("LIOB33_X0Y31", "RIOB33_X43Y43"),
}


def mapped(grid, tile, fields):
    window = grid.gridinfo_at_tilename(tile).bits[BlockType.CLB_IO_CLK]
    result = {}
    for field, value in fields.items():
        minor, offset = map(int, field.split("_"))
        if minor >= window.frames or offset >= window.words * 32:
            raise ValueError(f"Assignment {field} is outside {tile}")
        result[f"{window.base_address + minor:08x}", window.offset + offset // 32, offset % 32] = value
    return result


def serialize(delta):
    return {f"{frame}_{word:03d}_{bit:02d}": value for (frame, word, bit), value in sorted(delta.items())}


def expected(grid, profile):
    first, *remaining = PAIR_TILES[profile]
    is_bias = profile.startswith("bias-")
    fields = BIAS if is_bias else TMDS
    bank14 = mapped(grid, first, fields)
    power = mapped(grid, first, FULL_POWER) if is_bias else {}
    if remaining:
        bank34 = mapped(grid, remaining[0], fields)
        cases = {"baseline": {}, "bank14": bank14, "bank34": bank34, "both": bank14 | bank34}
        if is_bias:
            cases["both_full_power_bank14"] = bank14 | bank34 | power
    elif is_bias:
        cases = {"baseline": {}, "bias": bank14, "full_power": power, "bias_full_power": bank14 | power}
    else:
        cases = {"baseline": {}, "tmds": bank14}
    return {key: serialize(value) for key, value in cases.items()}


def verify(run, prediction, bitread, part):
    route_counts(run / "route-status.rpt")
    baseline = decode_bits(bitread, part, run / "baseline.bit")
    cases = {}
    for name, want in prediction["signed_frame_deltas"].items():
        path = run / f"{name}.bit"
        bits = baseline if name == "baseline" else decode_bits(bitread, part, path)
        got = serialize({position: int(position in bits) for position in baseline ^ bits})
        if got != want:
            differences = {key: (want.get(key), got.get(key)) for key in want.keys() | got.keys()
                           if want.get(key) != got.get(key)}
            raise ValueError(f"{name} has {len(differences)} frame mismatches: {sorted(differences.items())[:12]}")
        cases[name] = {"bitstream_sha256": digest(path), "signed_frame_delta": got}
    return {"cases": cases, "part": PART, "profile": prediction["profile"],
            "prediction_sha256": digest(run / "input-predictions.json"),
            "settings_sha256": digest(run / "settings.tsv"),
            "status": "exact-decoded-frame-data-match"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("predict", "verify"))
    parser.add_argument("profile", choices=PAIR_TILES)
    parser.add_argument("run", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    grid = Database(str(root), PART).grid()
    shape = expected(grid, args.profile)
    path = args.run / "input-predictions.json"
    if args.action == "predict":
        action = "x"
        result = {"part": PART, "part_yaml_sha256": digest(part), "profile": args.profile,
                  "pair_tiles": PAIR_TILES[args.profile], "signed_frame_deltas": shape}
    else:
        prediction = json.loads(path.read_text())
        if (prediction["profile"] != args.profile or prediction["part"] != PART
                or prediction["part_yaml_sha256"] != digest(part) or prediction["signed_frame_deltas"] != shape):
            raise ValueError("The prediction does not match the installed part or profile")
        action = "w"
        result = verify(args.run, prediction, args.openxc7 / "bin/bitread", part)
        path = args.run / "input-verification.json"
    with path.open(action) as output:
        output.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(path)


if __name__ == "__main__":
    main()
