#!/usr/bin/env python3
"""Identify configuration positions Vivado marks essential in a routed design."""

import argparse
from array import array
from collections import Counter, defaultdict
import csv
import gzip
from hashlib import sha256
import json
from pathlib import Path

from prjxray.db import Database
from prjxray.grid_types import BlockType

from verify_ram_bank_transfer import read_frames
import xc7target


PART = xc7target.PART
FRAME_WORDS = 101
ECC_WORD = 50
ECC_MASK = 0x1FFF


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def essential_file(path):
    fields = {}
    words = array("I")
    with path.open() as stream:
        if stream.readline().strip() != "Xilinx ASCII Bitstream":
            raise ValueError(f"Invalid essential-bits file {path}")
        for line in stream:
            key, separator, value = line.partition(":")
            if separator:
                fields[key.strip()] = value.strip()
            if key.strip() == "Bits":
                break
        for line in stream:
            line = line.strip()
            if not line:
                continue
            if len(line) != 32 or any(set(line) - {"0", "1"}):
                raise ValueError(f"Non-binary word in {path}")
            words.append(int(line, 2))
    if (fields["Part"] != "7a35tcpg236" or int(fields["Bits"]) != 32 * len(words)
            or len(words) % FRAME_WORDS):
        raise ValueError(f"Invalid part or length in {path}")
    return fields, words


def frame_offsets(frames, content):
    # EBC has one leading readback pad and two padding frames between
    # configuration rows. Check every decoded CLB/IO/clock frame against the
    # physical contents before applying this order to an essential-bit mask.
    offsets = {}
    offset = FRAME_WORDS
    row = None
    for frame in sorted(f for f in frames if f >> 23 == 0):
        next_row = frame >> 17
        if row is not None and row != next_row:
            offset += 2 * FRAME_WORDS
        row = next_row
        actual = list(content[offset:offset + FRAME_WORDS])
        if len(actual) != FRAME_WORDS:
            raise ValueError("Essential-bits content ended before the last CLB/IO/clock frame")
        actual[ECC_WORD] &= ~ECC_MASK
        if actual != frames[frame]:
            raise ValueError(f"Essential-bits content differs from the configured frame {frame:08x}")
        offsets[frame] = offset
        offset += FRAME_WORDS
    return offsets


def tile_windows(root, unknown):
    grid = Database(str(root), PART).grid()
    by_frame = {frame for frame, _ in unknown}
    owners = defaultdict(list)
    for tile in grid.tiles():
        info = grid.gridinfo_at_tilename(tile)
        geometry = info.bits.get(BlockType.CLB_IO_CLK)
        if geometry is None:
            continue
        for frame in range(geometry.base_address, geometry.base_address + geometry.frames):
            if frame not in by_frame:
                continue
            for word in range(geometry.offset, geometry.offset + geometry.words):
                if (frame, word) in unknown:
                    owners[frame, word].append((tile, info.tile_type))
    return owners


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bitstream", type=Path)
    parser.add_argument("device_positions", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    args = parser.parse_args()
    ebc = args.bitstream.with_suffix(".ebc")
    ebd = args.bitstream.with_suffix(".ebd")
    c_header, content = essential_file(ebc)
    d_header, mask = essential_file(ebd)
    # Vivado assigns separate software checksums to the content and mask.
    content_design = c_header["Design name"].split(";SW_CRC=", 1)[0]
    mask_design = d_header["Design name"].split(";SW_CRC=", 1)[0]
    if len(content) != len(mask) or content_design != mask_design:
        raise ValueError("The EBC and EBD files refer to different designs or layouts")
    if d_header["Type"] != "essential":
        raise ValueError("Expected an essential-bit mask")
    root = xc7target.database(args.openxc7)
    part = root / PART / "part.yaml"
    frames = read_frames(args.openxc7 / "bin/bitread", part, args.bitstream)
    offsets = frame_offsets(frames, content)
    all_essential = sum(word.bit_count() for word in mask)
    data_essential = 0
    ecc_essential = 0
    without_xray = 0
    without_role = 0
    cleared_without_role = 0
    pending = {}
    with gzip.open(args.device_positions, "rt") as source:
        seen = set()
        for row in csv.DictReader(source, delimiter="\t"):
            frame = int(row["frame"], 16)
            if frame not in offsets:
                continue
            word = int(row["word"])
            location = offsets[frame] + word
            if location in seen or not 0 <= word < FRAME_WORDS:
                raise ValueError("Duplicate or invalid device ledger coordinate")
            seen.add(location)
            essential = mask[location]
            if word == ECC_WORD:
                ecc_essential += (essential & ECC_MASK).bit_count()
                essential &= ~ECC_MASK
            if not essential:
                continue
            data_essential += essential.bit_count()
            no_xray = essential & ~int(row["xray_candidate"], 16)
            without_xray += no_xray.bit_count()
            unknown = no_xray & ~int(row["controlled"], 16)
            if unknown:
                without_role += unknown.bit_count()
                values = unknown & frames[frame][word]
                outside = unknown & ~int(row["tile_window"], 16)
                cleared_without_role += (unknown & ~values).bit_count()
                pending[frame, word] = (unknown, values, outside)
        if len(seen) != len(offsets) * FRAME_WORDS:
            raise ValueError("Device ledger did not cover every addressable CLB/IO/clock word")

    unaddressed = all_essential - data_essential - ecc_essential
    owners = tile_windows(root, pending)
    groups = Counter()
    args.output.mkdir()
    with (args.output / "essential-unmapped.tsv").open("x", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("frame", "word", "essential_mask_without_role",
                         "set_in_reference_mask", "outside_tile_window_mask", "tile_windows"))
        for (frame, word), (unknown, values, outside) in sorted(pending.items()):
            roles = sorted(owners.get((frame, word), []))
            group = ",".join(sorted({category for _, category in roles})) or "outside_tile_windows"
            groups[group] += unknown.bit_count()
            writer.writerow((f"{frame:08x}", word, f"{unknown:08x}", f"{values:08x}", f"{outside:08x}",
                             ",".join(tile for tile, _ in roles)))
    report = {
        "part": PART, "scope": "Vivado essential-bit mask for this design, checked against the EBC and raw frame data",
        "matched_clb_io_clk_frames": len(offsets), "ebc_frame_groups": len(content) // FRAME_WORDS,
        "data_positions_marked_essential": data_essential, "ecc_positions_marked_essential": ecc_essential,
        "essential_positions_outside_verified_frame_order": unaddressed,
        "essential_data_without_named_xray_assignment": without_xray,
        "essential_data_without_named_or_controlled_role": without_role,
        "cleared_essential_data_without_named_or_controlled_role": cleared_without_role,
        "pending_roles_by_covering_tile_types": groups,
        "ebc_sha256": digest(ebc), "ebd_sha256": digest(ebd), "bitstream_sha256": digest(args.bitstream),
        "frame_decoder_part_yaml_sha256": digest(part),
        "device_position_ledger_sha256": digest(args.device_positions),
        "unmapped_masks_sha256": digest(args.output / "essential-unmapped.tsv"),
    }
    (args.output / "essential-bit-audit.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
