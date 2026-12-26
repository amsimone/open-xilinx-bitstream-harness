#!/usr/bin/env python3
"""Count the frame positions of a 7-series part (XC7_PART, default Basys 3) and overlay build and experimental evidence."""

import argparse
from array import array
from collections import Counter, defaultdict
import csv
from functools import lru_cache
import gzip
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from prjxray.db import Database
from prjxray.grid_types import BlockType

from differential_input_corrections import MANIFEST as DIFFERENTIAL_INPUT_OVERLAY_MANIFEST
from differential_output_corrections import MANIFEST as DIFFERENTIAL_OVERLAY_MANIFEST
from dsp_arithmetic_corrections import MANIFEST as DSP_OVERLAY_MANIFEST
from config_center_assembly import MANIFEST as CONFIG_CENTER_MANIFEST
from idelay_pipeline_corrections import MANIFEST as IDELAY_OVERLAY_MANIFEST
from mmcm_compensation_corrections import MANIFEST as MMCM_OVERLAY_MANIFEST
from mmcm_fractional_counter_fasm import MANIFEST as MMCM_FRACTIONAL_COUNTER_MANIFEST
from mmcm_fractional_power_fasm import MANIFEST as MMCM_FRACTIONAL_POWER_MANIFEST
from mmcm_performance_clock_corrections import MANIFEST as MMCM_PERFORMANCE_MANIFEST
from part_layout import BLOCK_TYPES, ECC_MASK, ECC_WORD, FRAME_WORDS, data_mask, read_part_layout
from prjxray_corrections import MANIFEST as PRJXRAY_OVERLAY_MANIFEST
from xadc_assembly import MANIFEST as XADC_OVERLAY_MANIFEST
import xc7target


PART = xc7target.PART
MASKS = ("tile_window", "xray_candidate", "open_assigned", "open_set",
         "vivado_set", "vivado_corroborated", "controlled", "essential_without_role",
         "unexplained")
REPLAY_MATCHES = {
    "fixed_route_vivado_replay_matched",
    "clock_load_extension_matched",
    "clock_cmt_probe_matched",
}
INT_TILE_TYPES = ("INT_L", "INT_R")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def position(text):
    frame, word, bit = text.split("_")
    return int(frame, 16), int(word), int(bit)


class Inventory:
    def __init__(self, ranges):
        self.frames = [first + offset for first, count in ranges for offset in range(count)]
        self.offsets = {frame: index * FRAME_WORDS for index, frame in enumerate(self.frames)}
        if len(self.frames) != len(self.offsets):
            raise ValueError("Part layout repeats a frame address")
        self.masks = {label: array("I", [0]) * (len(self.frames) * FRAME_WORDS) for label in MASKS}

    def mark(self, label, frame, word, mask):
        if not 0 <= word < FRAME_WORDS or mask & ~data_mask(word):
            raise ValueError(f"{label} contains invalid or ECC bits at {frame:08x}:{word}")
        self.masks[label][self.offsets[frame] + word] |= mask

    def mark_bit(self, label, coord):
        frame, word, bit = coord
        self.mark(label, frame, word, 1 << bit)

    def window(self, geometry):
        for frame in range(geometry.base_address, geometry.base_address + geometry.frames):
            start = self.offsets[frame]
            for word in range(geometry.offset, geometry.offset + geometry.words):
                if not 0 <= word < FRAME_WORDS:
                    raise ValueError(f"Tile window outside frame {frame:08x}: word {word}")
                yield start + word, word


def inventory_tiles(inventory, database):
    grid = database.grid()
    windows = {}
    features = Counter()
    excluded = Counter()
    typed_windows = inventory.masks["tile_window"]

    @lru_cache(maxsize=None)
    def template(tile_type, block, frames, words, alias_start):
        segbits = database.get_tile_segbits(tile_type)
        masks = defaultdict(int)
        applicable = 0
        skipped = 0
        for name, assignments in segbits.segbits.get(block, {}).items():
            if name in segbits.ppips:
                continue
            local = [(bit.word_column, bit.word_bit // 32 - alias_start, bit.word_bit % 32)
                     for bit in assignments]
            if not all(0 <= frame < frames and 0 <= word < words for frame, word, _ in local):
                skipped += 1
                continue
            applicable += 1
            for frame, word, bit in local:
                masks[frame, word] |= 1 << bit
        return masks, applicable, skipped

    for tile in grid.tiles():
        info = grid.gridinfo_at_tilename(tile)
        if not info.bits:
            continue
        windows[tile] = info
        for block, geometry in info.bits.items():
            for index, word in inventory.window(geometry):
                typed_windows[index] |= data_mask(word)
            alias = geometry.alias
            tile_type = alias.tile_type if alias else info.tile_type
            start = alias.start_offset if alias else 0
            local, valid, skipped = template(tile_type, block, geometry.frames, geometry.words, start)
            key = info.tile_type, block.name
            features[key] += valid
            excluded[key] += skipped
            for (minor, offset), mask in local.items():
                frame = geometry.base_address + minor
                word = geometry.offset + offset
                if mask & ~data_mask(word):
                    raise ValueError(f"Project X-Ray template for {tile} assigns ECC at {frame:08x}:{word}")
                inventory.mark("xray_candidate", frame, word, mask)
    return windows, features, excluded, len(tuple(grid.tiles()))


def build_evidence(inventory, build, replay, database_commit, routing_sites):
    ledger = build / "feature-ledger.tsv"
    frames = build / "design.frames"
    report = json.loads((build / "build-ledger.json").read_text())
    sources = {
        "feature_ledger_sha256": digest(ledger),
        "frames_sha256": digest(frames),
        "bitstream_sha256": digest(build / "design.bit"),
    }
    if (report["build"]["part"] != PART or report["build"]["prjxray_db"] != database_commit
            or report["artifacts_sha256"]["design.frames"] != sources["frames_sha256"]
            or report["artifacts_sha256"]["design.bit"] != sources["bitstream_sha256"]):
        raise ValueError(f"Build metadata does not match the committed part database or artifacts in {build}")
    sources.update(top=report["build"]["top"], seed=int(report["build"]["seed"]))
    for key, manifest in (("prjxray_overlay", PRJXRAY_OVERLAY_MANIFEST),
                          ("differential_input_overlay", DIFFERENTIAL_INPUT_OVERLAY_MANIFEST),
                          ("differential_overlay", DIFFERENTIAL_OVERLAY_MANIFEST),
                          ("dsp_overlay", DSP_OVERLAY_MANIFEST),
                          ("idelay_pipeline_overlay", IDELAY_OVERLAY_MANIFEST),
                          ("mmcm_compensation_overlay", MMCM_OVERLAY_MANIFEST),
                          ("mmcm_fractional_power", MMCM_FRACTIONAL_POWER_MANIFEST),
                          ("mmcm_fractional_counter", MMCM_FRACTIONAL_COUNTER_MANIFEST),
                          ("mmcm_performance_overlay", MMCM_PERFORMANCE_MANIFEST),
                          ("config_center_overlay", CONFIG_CENTER_MANIFEST),
                          ("xadc_overlay", XADC_OVERLAY_MANIFEST)):
        if overlay := report["build"].get(key):
            if digest(build / manifest) != overlay:
                raise ValueError(f"Assembly correction evidence changed in {build}")
            sources[f"{key}_sha256"] = overlay
    if replay:
        evidence = replay / "replay-feature-evidence.tsv"
        verification = json.loads((replay / "replay-verification.json").read_text())
        if (verification["build_feature_ledger_sha256"] != sources["feature_ledger_sha256"]
                or verification["open_bitstream_sha256"] != sources["bitstream_sha256"]
                or verification["replay_feature_evidence_sha256"] != digest(evidence)):
            raise ValueError(f"Vivado evidence in {replay} is for a different build or has changed")
        sources["replay_feature_evidence_sha256"] = digest(evidence)
        for key in ("unresolved_open_only_positions", "unresolved_replay_only_positions"):
            for coord in verification[key]:
                inventory.mark_bit("unexplained", position(coord))
    else:
        evidence = ledger

    assignments = defaultdict(int)
    status = Counter()
    with evidence.open() as source:
        for row in csv.DictReader(source, delimiter="\t"):
            result = row.get("replay_status")
            if result:
                status[result] += 1
            if (row["tile_type"] in INT_TILE_TYPES and row["index"] == "0"
                    and result == "fixed_route_vivado_replay_matched"):
                tile, setting = row["feature"].split(".", 1)
                routing_sites[f"{row['tile_type']}.{setting}"].add(tile)
            for field in filter(None, row["frame_bits"].split(";")):
                coordinate, value = field.split("=")
                frame, word, bit = position(coordinate)
                mask = 1 << bit
                inventory.mark("open_assigned", frame, word, mask)
                if value == "1":
                    assignments[frame, word] |= mask
                if result in REPLAY_MATCHES:
                    inventory.mark("vivado_corroborated", frame, word, mask)
    if replay and status != verification["feature_instances_by_evidence"]:
        raise ValueError(f"Per-feature replay classification in {replay} differs from its summary")

    seen = set()
    with frames.open() as source:
        for line in source:
            address, payload = line.split(maxsplit=1)
            frame = int(address, 16)
            if frame in seen:
                raise ValueError(f"Duplicate frame {address} in {frames}")
            seen.add(frame)
            words = payload.strip().split(",")
            if len(words) != FRAME_WORDS:
                raise ValueError(f"Invalid word count for {address} in {frames}")
            for word, value in enumerate(words):
                bits = int(value, 16)
                expected = assignments.pop((frame, word), 0)
                if bits:
                    inventory.mark("open_set", frame, word, bits)
                if bits ^ expected:
                    inventory.mark("unexplained", frame, word, bits ^ expected)
    for (frame, word), bits in assignments.items():
        inventory.mark("unexplained", frame, word, bits)
    return sources


def mark_lut_bank(inventory, grid, record, templates):
    if record["part"] != PART or record["pin_map"] != "I0:A1 I1:A2 I2:A3 I3:A4 I4:A5 I5:A6":
        raise ValueError("Wrong part or pin mapping in LUT bank evidence")
    masks = {}
    for tile_type, slots in templates.items():
        for slot, roles in slots.items():
            group = defaultdict(int)
            for coordinate in roles:
                minor, word, bit, _ = map(int, coordinate.split("_"))
                group[minor, word] |= 1 << bit
            if sum(mask.bit_count() for mask in group.values()) != 64:
                raise ValueError(f"Incomplete LUT INIT mask for {tile_type} slot {slot}")
            masks[tile_type, int(slot)] = group
    total = 0
    for tile, slots in record["tile_slots"].items():
        if len(slots) != len(set(slots)):
            raise ValueError(f"Duplicate covered LUT slots at {tile}")
        info = grid.gridinfo_at_tilename(tile)
        geometry = info.bits[BlockType.CLB_IO_CLK]
        for slot in slots:
            for (minor, word), mask in masks[info.tile_type, slot].items():
                if not 0 <= minor < geometry.frames or not 0 <= word < geometry.words:
                    raise ValueError(f"LUT INIT mask falls outside the tile window at {tile}")
                inventory.mark("controlled", geometry.base_address + minor, geometry.offset + word, mask)
                total += mask.bit_count()
    if total != record["positions"]:
        raise ValueError("LUT INIT bank evidence count does not match its declared scope")


def record_controlled_routes(database, record, controlled_sites):
    grid = database.grid()
    block = BlockType.CLB_IO_CLK
    cases = record.get("cases")
    if not isinstance(cases, dict):
        return
    for case in cases.values():
        if "selected_mux_choices" not in case:
            continue
        selected = case["selected_mux_choices"]
        baseline = case.get("baseline_mux_choices", [])
        if (record["verification"] != "exact-decoded-frame-data-match"
                or not case["bitstream_sha256"] or len(selected) != case["selections"] or len(baseline) > len(selected)):
            raise ValueError("Input mux choices must be backed by a complete verified frame change")
        delta = {position(coord): value for coord, value in case["changed_positions"].items()}
        for choices, active in ((selected, True), (baseline, False)):
            for choice in choices:
                tile, feature = choice["tile"], choice["feature"]
                info = grid.gridinfo_at_tilename(tile)
                mapper = database.get_tile_segbits(info.tile_type)
                if info.tile_type not in INT_TILE_TYPES or feature not in mapper.segbits.get(block, {}):
                    raise ValueError(f"Unknown measured input mux choice {tile}/{feature}")
                fields = {(bit.word_column, bit.word_bit // 32, bit.word_bit % 32): bit.isset
                          for _, bit in mapper.feature_to_bits(info.bits, feature)}
                changes = fields.keys() & delta.keys()
                if not changes or any(delta[coord] != (fields[coord] == active) for coord in changes):
                    raise ValueError(f"The verified frame change does not confirm {tile}/{feature}")
                controlled_sites[feature].add(tile)


def controlled_evidence(inventory, paths, database, controlled_sites):
    sources = {}
    records = {path: json.loads(path.read_text()) for path in paths}
    lut_models = {digest(path): record for path, record in records.items()
                  if record.get("status") == "lut-init-bank-extracted"}
    bank_transfers = {
        "controlled-ff-init-transferred": "controlled-ff-init-extracted",
        "controlled-ff-reset-transferred": "controlled-ff-reset-extracted",
        "controlled-dsp-bank-transferred": "controlled-dsp-bank-extracted",
        "controlled-dsp-register-bank-transferred": "controlled-dsp-register-bank-extracted",
        "controlled-dsp-dport-transferred": "controlled-dsp-dport-extracted",
        "controlled-ram36-output-transferred": "controlled-ram36-output-extracted",
        "controlled-ram36-width-transferred": "controlled-ram36-width-extracted",
        "controlled-slicem-storage-transferred": "controlled-slicem-storage-extracted",
        "controlled-slicem-cascade-transferred": "controlled-slicem-cascade-extracted",
        "controlled-slicem-wide-ram-transferred": "controlled-slicem-wide-ram-extracted",
        "controlled-io-pci-transferred": "controlled-io-pci-extracted",
        "controlled-idelay-variable-modes-transferred": "controlled-idelay-variable-modes-verified",
    }
    bank_models = {digest(path): record["status"] for path, record in records.items()
                   if record.get("status") in bank_transfers.values()}
    pseudo_differential_models = {digest(path) for path, record in records.items()
                                  if record.get("status") == "controlled-io-pseudo-differential-verified"
                                  and record.get("bank") == 14}
    grid = database.grid()
    for path, data in records.items():
        if data.get("status") == "lut-init-bank-extracted":
            mark_lut_bank(inventory, grid, data, data["templates"])
        elif data.get("status") == "lut-init-bank-verified":
            model = lut_models.get(data["model_sha256"])
            if model is None:
                raise ValueError(f"The extraction model for {path} must be included")
            mark_lut_bank(inventory, grid, data, model["templates"])
        elif data.get("status") == "ram-init-transfer-verified":
            if data["part"] != PART or data["positions"] != 36864 * len(data["tile_windows"]):
                raise ValueError(f"Unsupported RAM transfer evidence {path}")
            for window in data["tile_windows"]:
                first = int(window["first"], 16)
                for frame in range(first, first + window["frames"]):
                    for word, mask in data["relative_word_masks"].items():
                        inventory.mark("controlled", frame, window["word_offset"] + int(word), int(mask, 16))
        elif "controlled_frame_masks" in data:
            if data["part"] != PART or data["status"] not in {
                "controlled-ram-init-verified", "controlled-io-verified", "supplement-verified",
                "controlled-ff-init-extracted", "controlled-ff-init-transferred",
                "controlled-ff-reset-extracted", "controlled-ff-reset-transferred",
                "controlled-dsp-bank-extracted", "controlled-dsp-bank-transferred",
                "controlled-dsp-register-bank-extracted", "controlled-dsp-register-bank-transferred",
                "controlled-dsp-dport-extracted", "controlled-dsp-dport-transferred",
                "controlled-ram36-output-extracted", "controlled-ram36-output-transferred",
                "controlled-ram36-width-extracted", "controlled-ram36-width-transferred",
                "controlled-ram36-disabled-ports-verified",
                "controlled-ram36-sdp-ecc-verified",
                "controlled-iserdes-width-transferred",
                "controlled-iserdes-width-expansion-verified",
                "controlled-iserdes-states-verified",
                "controlled-mmcm-clock-divider-verified",
                "controlled-mmcm-boolean-verified",
                "controlled-mmcm-fine-phase-transferred",
                "controlled-mmcm-spread-spectrum-transferred",
                "controlled-mmcm-spread-period-transferred",
                "controlled-mmcm-compensation-verified",
                "controlled-mmcm-fractional-power-verified",
                "controlled-mmcm-fractional-counter-verified",
                "controlled-mmcm-integer-waveforms-verified",
                "controlled-mmcm-mixed-settings-verified",
                "controlled-mmcm-performance-clock-verified",
                "controlled-mmcm-performance-clock-enables-verified",
                "controlled-pll-settings-transferred",
                "controlled-pll-waveforms-predicted",
                "controlled-bufhce-settings-transferred",
                "controlled-phaser-performance-clock-verified",
                "controlled-phaser-parameters-transferred",
                "controlled-phaser-parameters-transferred-to-upper-region",
                "controlled-phaser-divider-offset-transferred",
                "controlled-phaser-dqs-fields-transferred",
                "controlled-phaser-ref-polarity-transferred",
                "controlled-phaser-ref-live-powerdown-verified",
                "controlled-phaser-in-reset-inversion-transferred",
                "controlled-phaser-output-source-transferred",
                "controlled-phaser-in-phy-mode-verified",
                "controlled-hardblock-attribute-bits-verified",
                "controlled-single-setting-sweep-verified",
                "controlled-io-standard-sweep-verified",
                "controlled-uniform-sweep-verified",
                "controlled-tile-variant-verified",
                "controlled-phaser-reference-clock-channel-roles-verified",
                "controlled-phaser-reference-clock-absolute-profiles-verified",
                "controlled-config-center-verified",
                "controlled-icap-sites-verified", "controlled-database-update-measured",
                "controlled-database-clock-io-measured", "controlled-bufmr-inputs-verified", "bufg-fifo-startup-fields-verified", "io-logic-fields-verified",
                "controlled-xadc-init-verified",
                "controlled-xadc-clock-inversion-verified",
                "controlled-xadc-presence-verified",
                "controlled-xadc-input-profile-verified",
                "controlled-xadc-auxiliary-pads-transferred",
                "controlled-xadc-auxiliary-pad-pair-transferred",
                "controlled-xadc-auxiliary-single-pads-transferred",
                "controlled-idelay-variable-modes-verified",
                "controlled-idelay-variable-modes-transferred",
                "controlled-slicem-storage-extracted", "controlled-slicem-storage-transferred",
                "controlled-slicem-cascade-extracted", "controlled-slicem-cascade-transferred",
                "controlled-slicem-wide-ram-extracted", "controlled-slicem-wide-ram-transferred",
                "controlled-slicem-write-enable-verified",
                "controlled-slicem-mc31-mux-verified",
                "controlled-io-pci-extracted", "controlled-io-pci-transferred",
                "controlled-io-differential-slots-verified",
                "controlled-io-differential-input-verified",
                "controlled-io-pseudo-differential-verified",
                "controlled-dsp-arithmetic-extracted", "controlled-dsp-arithmetic-transferred",
                "controlled-routing-verified", "controlled-dsp-pattern-verified",
                "controlled-routing-implicit-verified",
            }:
                raise ValueError(f"Unsupported controlled frame masks {path}")
            required_model = bank_transfers.get(data["status"])
            if required_model and bank_models.get(data.get("model_sha256", data.get("basis_sha256"))) != required_model:
                raise ValueError(f"The extraction model for {path} must be included")
            if (data["status"] == "controlled-io-pseudo-differential-verified" and data["bank"] == 34
                    and data["source_model_sha256"] not in pseudo_differential_models):
                raise ValueError(f"The Bank 14 pseudo-differential model for {path} must be included")
            for pattern in data["controlled_frame_masks"]:
                for address in pattern["frame_ranges"]:
                    first = int(address["first"], 16)
                    for frame in range(first, first + address["frames"]):
                        for word, mask in pattern["word_masks"].items():
                            inventory.mark("controlled", frame, int(word), int(mask, 16))
            if data["status"] == "controlled-routing-verified":
                record_controlled_routes(database, data, controlled_sites)
            if data["status"] == "controlled-routing-implicit-verified" or (
                    data["status"] == "controlled-routing-verified" and data.get("implicit_mux_choices")):
                if data["verification"] != "exact-decoded-frame-data-match" or not data["native_pips_sha256"]:
                    raise ValueError(f"Implicit choices lack native route evidence in {path}")
                for choice in data["implicit_mux_choices"]:
                    tile, feature = choice["tile"], choice["feature"]
                    kind = grid.gridinfo_at_tilename(tile).tile_type
                    mapper = database.get_tile_segbits(kind)
                    if (kind not in INT_TILE_TYPES or feature not in mapper.ppips
                            or feature in mapper.segbits.get(BlockType.CLB_IO_CLK, {})):
                        raise ValueError(f"Unexpected implicit route assignment {tile}/{feature}")
                    controlled_sites[feature].add(tile)
        elif "entries" in data:
            if (data["part"] != PART or data["status"] not in {"held-out-verified", "transfer-verified"}):
                raise ValueError(f"Unsupported LUT evidence {path}")
            for entry in data["entries"]:
                for row in entry["words"]:
                    inventory.mark("controlled", int(row["frame"], 16), row["word"], int(row["mask"], 16))
        elif data.get("experiment", {}).get("part") == PART and all(item["matched"] for item in data["results"].values()):
            prediction = data["prediction"]
            coords = (prediction["coordinates"].values() if "coordinates" in prediction
                      else prediction["local"].keys() | prediction["bypass"].keys())
            for coord in coords:
                inventory.mark_bit("controlled", position(coord))
        else:
            raise ValueError(f"Unsupported controlled evidence {path}")
        sources[path.name] = digest(path)
    return sources


def collected_evidence(inventory, folders):
    """Positions of collect_position_evidence.py. Confirmed clear positions are counted, but are no evidence of a role."""
    sources = {}
    for folder in folders:
        record, table = json.loads((folder / "evidence.json").read_text()), folder / "positions.tsv.gz"
        if record["part"] != PART or record["status"] != "held-out-rows-matched" or record["positions_sha256"] != digest(table):
            raise ValueError(f"Position evidence in {folder} is for another part or has changed")
        clear = 0
        with gzip.open(table, "rt") as source:
            for row in csv.DictReader(source, delimiter="\t"):
                frame, word = int(row["frame"], 16), int(row["word"])
                inventory.mark("vivado_corroborated", frame, word, int(row["set"], 16) & data_mask(word))
                inventory.mark("vivado_set", frame, word, int(row["observed"], 16) & data_mask(word))
                clear += (int(row["clear"], 16) & ~int(row["set"], 16) & ~inventory.masks["controlled"][inventory.offsets[frame] + word] & data_mask(word)).bit_count()
        sources[digest(folder / "evidence.json")] = {"designs": len(record["designs"]), "counts": record["counts"], "confirmed_clear_only": clear}
    return sources


def vivado_observations(inventory, bitread, part, bitstreams):
    sources = {}
    for path in bitstreams:
        output = subprocess.check_output([bitread, "-y", "-part_file", part, path], text=True)
        count = 0
        for line in output.splitlines():
            if line.startswith("bit_"):
                inventory.mark_bit("vivado_set", position(line.removeprefix("bit_")))
                count += 1
        sources[digest(path)] = count
    return sources


def essential_observations(inventory, reports, part):
    sources = {}
    for run in reports:
        manifest = run / "essential-bit-audit.json"
        table = run / "essential-unmapped.tsv"
        report = json.loads(manifest.read_text())
        if (report["part"] != PART or report["frame_decoder_part_yaml_sha256"] != digest(part)
                or report["unmapped_masks_sha256"] != digest(table)):
            raise ValueError(f"Essential-bit evidence differs from its accepted inputs in {run}")
        with table.open() as source:
            for row in csv.DictReader(source, delimiter="\t"):
                frame = int(row["frame"], 16)
                word = int(row["word"])
                index = inventory.offsets[frame] + word
                verified = inventory.masks["controlled"][index] | inventory.masks["xray_candidate"][index]
                pending = int(row["essential_mask_without_role"], 16) & ~verified
                inventory.mark("essential_without_role", frame, word, pending)
        sources[report["bitstream_sha256"]] = digest(manifest)
    return sources


def write_positions(inventory, output):
    by_block = defaultdict(Counter)
    observed_counts = Counter()
    layers = list(inventory.masks.values())
    block_names = {value: key for key, value in BLOCK_TYPES.items()}
    with gzip.open(output, "wt", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("frame", "word", "frame_ecc", *MASKS))
        for index, masks in enumerate(zip(*layers)):
            row, word = divmod(index, FRAME_WORDS)
            frame = inventory.frames[row]
            ecc = ECC_MASK if word == ECC_WORD else 0
            window, candidate, assigned, open_set, vivado_set, replay, controlled, _, _ = masks
            observed = open_set | vivado_set
            verified = replay | controlled
            writer.writerow((f"{frame:08x}", word, f"{ecc:08x}", *(f"{mask:08x}" for mask in masks)))
            counts = by_block[block_names[frame >> 23]]
            counts["positions"] += 32
            counts["frame_ecc"] += ecc.bit_count()
            for label, mask in zip(MASKS, masks):
                counts[label] += mask.bit_count()
            counts["unattributed_data_positions"] += (data_mask(word) & ~candidate).bit_count()
            counts["unobserved_data_positions"] += (
                data_mask(word) & ~(assigned | observed | verified)
            ).bit_count()
            counts["positions_corroborated_or_controlled"] += verified.bit_count()
            counts["observed_set_without_xray"] += (observed & ~candidate).bit_count()
            counts["data_without_tile_window"] += (data_mask(word) & ~window).bit_count()
            observed_counts["set_positions"] += observed.bit_count()
            observed_counts["set_positions_without_independent_evidence"] += (observed & ~verified).bit_count()
            observed_counts["set_positions_without_candidate_or_independent_evidence"] += (
                observed & ~(candidate | verified)
            ).bit_count()
    return by_block, observed_counts


def write_tile_stats(inventory, windows, features, excluded, output):
    stats = defaultdict(Counter)
    for info in windows.values():
        for block, geometry in info.bits.items():
            key = info.tile_type, block.name
            counts = stats[key]
            counts["tile_windows"] += 1
            for index, word in inventory.window(geometry):
                counts["data_positions"] += data_mask(word).bit_count()
                for label, layer in inventory.masks.items():
                    if label != "tile_window":
                        counts[label] += layer[index].bit_count()
    fields = ("tile_type", "block", "tile_windows", "data_positions", *MASKS[1:],
              "xray_feature_instances", "template_entries_outside_window")
    with output.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for (tile, block), counts in sorted(stats.items()):
            key = tile, block
            writer.writerow({
                "tile_type": tile, "block": block, **counts,
                "xray_feature_instances": features[key], "template_entries_outside_window": excluded[key],
            })


def write_int_routing_templates(database, routing_sites, controlled_sites, output):
    block = BlockType.CLB_IO_CLK
    grid = database.grid()

    @lru_cache(maxsize=None)
    def clock_row(site):
        return grid.gridinfo_at_tilename(site).bits[block].base_address >> 17

    summary = {}
    with output.open("x", newline="") as stream:
        rows = csv.writer(stream, delimiter="\t", lineterminator="\n")
        columns = ("tile_type", "feature", "upstream_mapping", "replayed_tiles", "replayed_clock_rows")
        rows.writerow(columns + (("controlled_tiles", "controlled_clock_rows") if controlled_sites else ()))
        for tile_type in INT_TILE_TYPES:
            mapper = database.get_tile_segbits(tile_type)
            direct = mapper.segbits.get(block, {})
            candidates = set()
            for pip in database.get_tile_type(tile_type).get_pips():
                candidates.add(f"{tile_type}.{pip.net_to}.{pip.net_from}")
                if not pip.is_directional:
                    candidates.add(f"{tile_type}.{pip.net_from}.{pip.net_to}")
            counts = Counter()
            for feature in sorted(candidates):
                sites = routing_sites.get(feature, set())
                measured = controlled_sites.get(feature, set())
                regions = len({clock_row(site) for site in sites})
                if feature in mapper.ppips:
                    scope = "implicit"
                    if measured:
                        counts["implicit_controlled"] += 1
                elif feature in direct:
                    scope = "named"
                    counts["named_replayed"] += bool(sites)
                    counts["named_replayed_at_multiple_tiles"] += len(sites) > 1
                    counts["named_replayed_in_multiple_clock_rows"] += regions > 1
                    if controlled_sites:
                        counts["named_controlled"] += bool(measured)
                        counts["named_verified"] += bool(sites or measured)
                else:
                    scope = "without_named_assignment"
                counts[scope] += 1
                row = (tile_type, feature, scope, len(sites), regions)
                rows.writerow(row + ((len(measured), len({clock_row(site) for site in measured}))
                                     if controlled_sites else ()))
            summary[tile_type] = counts
    return summary


def vivado_site_evidence(directory, database):
    table = directory / "vivado-sites.tsv"
    manifest = directory / "vivado-site-inventory.tsv"
    metadata = dict(row.split("\t", 1) for row in manifest.read_text().splitlines())
    if metadata["part"] != PART or metadata["version"] != "2026.2":
        raise ValueError("Vivado site inventory is for a different part or reference release")
    published = {}
    types = defaultdict(Counter)
    with table.open() as source:
        for row in csv.DictReader(source, delimiter="\t"):
            site = row["site"]
            prohibit = row["prohibit"]
            if site in published or prohibit not in {"0", "1"}:
                raise ValueError(f"Invalid or duplicate Vivado placement record for {site}")
            published[site] = row["site_type"]
            types[row["site_type"]]["reported"] += 1
            types[row["site_type"]]["reported_prohibited"] += int(prohibit)
    if len(published) != int(metadata["site_count"]):
        raise ValueError("Vivado site inventory count differs from its metadata")
    grid = database.grid()
    upstream = {site: kind for name in grid.tiles()
                for site, kind in grid.gridinfo_at_tilename(name).sites.items()}
    return {
        "visible_sites": len(published),
        "visible_types": types,
        "names_only_in_xray": len(upstream.keys() - published.keys()),
        "names_only_in_vivado": len(published.keys() - upstream.keys()),
        "type_differences_for_shared_names": sum(published[k] != upstream[k] for k in published.keys() & upstream.keys()),
        "metadata_sha256": digest(manifest),
        "site_table_sha256": digest(table),
        "scope": "Vivado-visible sites and PROHIBIT values. Placement and routing tests establish legal use.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--build", type=Path, action="append", default=[])
    parser.add_argument("--replay", type=Path, nargs=2, metavar=("BUILD", "REPLAY"), action="append", default=[])
    parser.add_argument("--controlled", type=Path, action="append", default=[])
    parser.add_argument("--position-evidence", type=Path, action="append", default=[], help="folder of collect_position_evidence.py")
    parser.add_argument("--field-comparison", type=Path, action="append", default=[])
    parser.add_argument("--essential-audit", type=Path, action="append", default=[])
    parser.add_argument("--vivado-sites", type=Path)
    parser.add_argument("--vivado-reference", type=Path, action="append", default=[])
    args = parser.parse_args()

    root = xc7target.database(args.openxc7)
    database = Database(str(root), PART)
    database_commit = subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD"], text=True).strip()
    part = root / PART / "part.yaml"
    idcode, ranges = read_part_layout(part)
    inventory = Inventory(ranges)
    windows, features, excluded, tiles = inventory_tiles(inventory, database)
    builds = {run.resolve(strict=True): None for run in args.build}
    builds.update((run.resolve(strict=True), replay.resolve(strict=True)) for run, replay in args.replay)
    routing_sites = defaultdict(set)
    controlled_sites = defaultdict(set)
    evidence = [build_evidence(inventory, run, replay, database_commit, routing_sites) for run, replay in builds.items()]
    controlled = controlled_evidence(inventory, args.controlled, database, controlled_sites)
    collected = collected_evidence(inventory, args.position_evidence)
    essential = essential_observations(inventory, args.essential_audit, part)
    references = {path.resolve(strict=True) for path in args.vivado_reference}
    references.update(replay / "replay.bit" for replay in builds.values() if replay)
    observed = vivado_observations(inventory, args.openxc7 / "bin/bitread", part, sorted(references))
    field_comparisons = {}
    for comparison in args.field_comparison:
        record = json.loads(comparison.read_text())
        if (record["part"] != PART or record["status"] != "vivado-field-matched"
                or record["bitstreams_sha256"]["vivado"] not in observed
                or record["bitstreams_sha256"]["open"] not in {build["bitstream_sha256"] for build in evidence}):
            raise ValueError(f"Field comparison {comparison} does not match the inventoried bitstreams")
        for coord in record["matched_positions"]:
            inventory.mark_bit("vivado_corroborated", position(coord))
        field_comparisons[comparison.name] = digest(comparison)
    for index, (open_set, vivado_set, candidate, verified) in enumerate(zip(
        inventory.masks["open_set"], inventory.masks["vivado_set"],
        inventory.masks["xray_candidate"], inventory.masks["controlled"],
    )):
        collected_here = inventory.masks["vivado_corroborated"][index] if args.position_evidence else 0
        inventory.masks["unexplained"][index] |= (open_set | vivado_set) & ~(candidate | verified | collected_here)

    args.output.mkdir()
    by_block, observed_counts = write_positions(inventory, args.output / "device-positions.tsv.gz")
    write_tile_stats(inventory, windows, features, excluded, args.output / "tile-coverage.tsv")
    routing_path = args.output / "int-routing-templates.tsv"
    routing = write_int_routing_templates(database, routing_sites, controlled_sites, routing_path)
    totals = Counter()
    for counts in by_block.values():
        totals.update(counts)
    # The accepted Basys 3 snapshot is compared field by field, so its output keeps its form.
    extra = {}
    data, outside = totals["positions"] - totals["frame_ecc"], totals["data_without_tile_window"]
    inside = sum((masks[0] & (masks[1] | masks[2])).bit_count() for masks in zip(*(inventory.masks[label] for label in ("tile_window", "vivado_corroborated", "controlled"))))
    clear_only = sum(source["confirmed_clear_only"] for source in collected.values())
    if args.position_evidence:
        extra["headline"] = {"data_positions": data, "inside_tiles": data - outside, "with_evidence": totals["positions_corroborated_or_controlled"], "with_evidence_inside_tiles": inside,
                             "percent_of_all": round(100 * totals["positions_corroborated_or_controlled"] / data, 2), "percent_inside_tiles": round(100 * inside / (data - outside), 2),
                             "percent_of_all_with_confirmed_clear": round(100 * (totals["positions_corroborated_or_controlled"] + clear_only) / data, 2), "confirmed_clear_only": clear_only,
                             "set_without_evidence": observed_counts["set_positions_without_independent_evidence"], "never_set": totals["unobserved_data_positions"]}
        extra["position_evidence"] = collected
    result = {
        "scope": "Addressable configuration frame positions for the Basys 3 part" if PART == "xc7a35tcpg236-1" else f"Addressable configuration frame positions of the {PART}",
        "part": PART, "idcode": f"{idcode:08x}", "frames": len(inventory.frames),
        "tiles": tiles, "tiles_with_configuration_windows": len(windows),
        "xray_feature_instances_with_dedicated_bits": sum(features.values()),
        "xray_template_entries_outside_tile_windows": sum(excluded.values()),
        **extra, "by_block": by_block, "positions": totals, "observations": observed_counts,
        "int_routing_templates": {"by_tile_type": routing, "template_table_sha256": digest(routing_path)},
        "prjxray_db": database_commit,
        "part_yaml_sha256": digest(part),
        "tilegrid_sha256": digest(root / database.fabric / "tilegrid.json"),
        "builds": evidence, "controlled_records_sha256": controlled,
        "field_comparisons_sha256": field_comparisons,
        "essential_audit_reports_sha256": essential,
        "vivado_reference_bitstreams": observed,
    }
    if args.vivado_sites:
        result["vivado_device_view"] = vivado_site_evidence(args.vivado_sites, database)
    (args.output / "device-coverage.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"headline": extra["headline"], "totals": totals} if extra else totals, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
