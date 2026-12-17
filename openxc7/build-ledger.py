#!/usr/bin/env python3
"""Inventory the enabled features and frame assignments of an openXC7 build."""

import argparse
from collections import Counter, defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import fasm
from prjxray.db import Database

from config_center_assembly import ASSEMBLED as CONFIG_CENTER_FASM
from config_center_assembly import database_for_run as config_center_database_for_run
from differential_input_corrections import database_for_run as differential_input_database_for_run
from differential_output_corrections import database_for_run as differential_database_for_run
from dsp_arithmetic_corrections import database_for_run as dsp_database_for_run
from idelay_pipeline_corrections import database_for_run as idelay_database_for_run
from mmcm_compensation_corrections import ADDED as MMCM_COMPENSATION_FEATURE, FASM as MMCM_COMPENSATION_FASM
from mmcm_compensation_corrections import database_for_run as mmcm_database_for_run
from mmcm_fractional_counter_fasm import ASSEMBLED as MMCM_COUNTER_FASM
from mmcm_fractional_counter_fasm import verify as verify_fractional_counter
from mmcm_fractional_power_fasm import verify_fragment as verify_fractional_power
from mmcm_performance_clock_corrections import database_for_run as performance_database_for_run
from prjxray_corrections import database_for_run
from ram36_ecc_fasm import ADDED_FASM, routed_ecc_features
from xadc_assembly import database_for_run as xadc_database_for_run
import xc7target


def enabled_features(lines):
    for line in lines:
        if line.set_feature:
            for item in fasm.canonical_features(line.set_feature):
                yield item.feature, item.start or 0


def assembler_stepdown_features(database, part, declared):
    """Account for the bank-wide STEPDOWN propagation in fasm2frames."""
    used_sites = set()
    requests = defaultdict(set)
    for feature, _ in declared:
        fields = feature.split(".", 2)
        if len(fields) != 3:
            continue
        tile, site, tag = fields
        if "IOB33" in tile:
            used_sites.add((tile, site))
        if "STEPDOWN" in tag:
            requests[tile].add(tag)
    if not requests:
        return set()

    part_root = Path(database.db_root) / part
    locations = json.loads((part_root / "part.json").read_text())["iobanks"]
    tile_to_bank = {f"HCLK_IOI3_{location}": bank for bank, location in locations.items()}
    with (part_root / "package_pins.csv").open() as source:
        tile_to_bank.update((row["tile"], row["bank"]) for row in csv.DictReader(source))
    tags_by_bank = defaultdict(set)
    for tile, tags in requests.items():
        # An IOB tile without a bonded pad has no package bank; its explicit STEPDOWN is assembled as
        # given (openxc7/prjxray-fasm2frames-unbonded-stepdown.patch).
        if tile in tile_to_bank:
            tags_by_bank[tile_to_bank[tile]].update(tags)

    grid = database.grid()
    propagated = set()
    for tile, bank in tile_to_bank.items():
        if bank not in tags_by_bank:
            continue
        if "IOB33" in tile:
            sites = {f"IOB_Y{int(site[-1]) % 2}" for site in grid.gridinfo_at_tilename(tile).sites}
            for site in sites:
                if (tile, site) not in used_sites:
                    propagated.update((f"{tile}.{site}.{tag}", 0) for tag in tags_by_bank[bank])
        if "HCLK_IOI3" in tile:
            propagated.add((f"{tile}.STEPDOWN", 0))
    return propagated - declared


def inventory(run, database, part, ecc_digest, compensation, fractional_power, fractional_counter, config_center):
    source = run / (MMCM_COMPENSATION_FASM if compensation else "design.fasm")
    counter_fields = verify_fractional_counter(run, source, fractional_counter)
    if fractional_counter:
        source = run / MMCM_COUNTER_FASM
    if config_center is not None:
        source = run / CONFIG_CENTER_FASM
    explicit = set(enabled_features(fasm.parse_fasm_filename(str(source))))
    compensation_fields = {(name, index) for name, index in explicit
                           if compensation and name.endswith("." + MMCM_COMPENSATION_FEATURE)}
    fractional_fields = verify_fractional_power(run, explicit, fractional_power)
    config_fields = config_center or set()
    explicit -= compensation_fields | fractional_fields | counter_fields | config_fields
    ecc = set()
    if ecc_digest:
        fragment = (run / ADDED_FASM).read_bytes()
        ecc = {(name, 0) for name in fragment.decode().splitlines()}
        want = {(name, 0) for name in routed_ecc_features(run, database)}
        if sha256(fragment).hexdigest() != ecc_digest or not ecc or not ecc <= want or not want <= explicit:
            raise ValueError("RAMB36 ECC FASM differs from its recorded routed settings")
        explicit -= ecc
    required = set(enabled_features(fasm.parse_fasm_string(
        "\n".join(sorted(database.get_required_fasm_features(part)))
    )))
    implied = (ecc | compensation_fields | fractional_fields | counter_fields | config_fields
               | assembler_stepdown_features(database, part, explicit | required | ecc))
    grid = database.grid()
    rows = []
    assignments = {}
    conflicts = set()
    counts = Counter()
    by_tile = defaultdict(Counter)
    for feature, index in sorted(explicit | required | implied):
        tile, name = feature.split(".", 1)
        origins = ",".join(origin for origin, entries in (
            ("nextpnr", explicit), ("part-required", required), ("assembler-derived", implied)
        ) if (feature, index) in entries)
        tile_type = "unknown"
        coordinates = []
        try:
            info = grid.gridinfo_at_tilename(tile)
            tile_type = info.tile_type
            records = grid.get_tile_segbits_at_tilename(tile).feature_to_bits(
                info.bits, f"{tile_type}.{name}", index
            )
            coordinates = [(bit.word_column, bit.word_bit // 32, bit.word_bit % 32, bit.isset)
                           for _, bit in records]
        except KeyError:
            status = "missing_mapping"
        else:
            status = "bit_mapping" if coordinates else "no_direct_bits"
            for frame, word, bit, value in coordinates:
                position = (frame, word, bit)
                if position in assignments and assignments[position] != value:
                    conflicts.add(position)
                assignments[position] = value

        counts[status] += 1
        by_tile[tile_type][status] += 1
        rows.append((feature, index, origins, tile_type, status, ";".join(
            f"{frame:08x}_{word:03d}_{bit:02d}={int(value)}"
            for frame, word, bit, value in sorted(coordinates)
        )))
    with (run / "feature-ledger.tsv").open("w", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("feature", "index", "origin", "tile_type", "xray_status", "frame_bits"))
        writer.writerows(rows)

    stats = {
        "nextpnr_enabled_feature_instances": len(explicit),
        "part_required_feature_instances": len(required),
        "unique_feature_instances": len(rows),
        "bit_mapping": counts["bit_mapping"],
        "no_direct_bits": counts["no_direct_bits"],
        "missing_mapping": counts["missing_mapping"],
        "assignment_conflicts": len(conflicts),
        "by_tile_type": dict(sorted(by_tile.items())),
    }
    if implied:
        stats["assembler_derived_feature_instances"] = len(implied)
    return stats, assignments


def audit_frames(path, assignments):
    seen_frames = set()
    observed = set()
    for line in path.read_text().splitlines():
        frame, words = line.split(maxsplit=1)
        address = int(frame, 16)
        if address in seen_frames:
            raise ValueError(f"Duplicate assembled frame {frame}")
        seen_frames.add(address)
        values = [int(value, 16) for value in words.split(",")]
        if len(values) != 101:
            raise ValueError(f"Expected 101 words in assembled Series-7 frame {frame}")
        for word, value in enumerate(values):
            while value:
                lowest_bit = value & -value
                observed.add((address, word, lowest_bit.bit_length() - 1))
                value ^= lowest_bit
    predicted = {position for position, value in assignments.items() if value}
    return {
        "assembled_frame_count": len(seen_frames),
        "observed_set_bits": len(observed),
        "set_bits_without_direct_attribution": len(observed - predicted),
        "expected_set_bits_missing": len(predicted - observed),
        "assigned_bits_in_missing_frames": sum(frame not in seen_frames for frame, _, _ in assignments),
        "scope": "Frame data before bitstream headers and integrity fields",
    }


def routed_luts(run):
    if not (run / "routed.json").is_file():
        return []
    modules = json.loads((run / "routed.json").read_text())["modules"]
    lut_cells = []
    for module in modules.values():
        for name, cell in sorted(module["cells"].items()):
            if cell["type"] != "SLICE_LUTX":
                continue
            attrs = cell["attributes"]
            pins = {logical: port.removeprefix("X_ORIG_PORT_")
                    for port, logical in sorted(attrs.items())
                    if port.startswith("X_ORIG_PORT_") and logical.startswith("I")}
            lut_cells.append({
                "cell": name,
                "bel": attrs.get("NEXTPNR_BEL"),
                "primitive": attrs.get("X_ORIG_TYPE"),
                "init": cell["parameters"].get("INIT"),
                "physical_input_pins": dict(sorted(pins.items())),
            })
    return lut_cells


def check_bitstream(codec, bitstream):
    with TemporaryDirectory(prefix="xc7-ledger-") as directory:
        output = Path(directory) / "roundtrip.bit"
        subprocess.run([codec, "roundtrip", bitstream, output], check=True)
        if output.read_bytes() != bitstream.read_bytes():
            raise ValueError("Rust bitstream round trip did not preserve the build output")
    return "byte-exact-round-trip"


def manifest(path):
    if not path.is_file():
        return {}
    return {
        Path(filename).name: digest
        for digest, filename in (line.split(maxsplit=1) for line in path.read_text().splitlines())
    }



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--openxc7", type=Path, default=Path.home() / "openxc7")
    parser.add_argument("--codec", type=Path)
    args = parser.parse_args()
    run = args.run.resolve(strict=True)
    metadata = dict(line.split("\t", 1) for line in (run / "build.tsv").read_text().splitlines())
    root = differential_input_database_for_run(run, xc7target.database(args.openxc7, metadata["part"]),
                                               metadata.get("differential_input_overlay"))
    root = differential_database_for_run(run, root,
                                         metadata.get("differential_overlay"), downstream_fasm="dsp_overlay" in metadata)
    if "differential_overlay" in metadata and "dsp_overlay" in metadata:
        intermediate = run / "differential.fasm"
        if intermediate.read_bytes() != (run / "pre-dsp.fasm").read_bytes():
            raise ValueError("The DSP assembly input differs from the differential output assembly")
    root = dsp_database_for_run(run, root, metadata.get("dsp_overlay"))
    root = database_for_run(run, root, metadata.get("prjxray_overlay"))
    root = idelay_database_for_run(run, root, metadata.get("idelay_pipeline_overlay"))
    root = performance_database_for_run(run, root, metadata.get("mmcm_performance_overlay"))
    compensation = metadata.get("mmcm_compensation_overlay")
    root = mmcm_database_for_run(run, root, compensation)
    source = run / (MMCM_COMPENSATION_FASM if compensation else "design.fasm")
    if "mmcm_fractional_counter" in metadata:
        source = run / MMCM_COUNTER_FASM
    root, config_center = config_center_database_for_run(run, source, root, metadata.get("config_center_overlay"))
    if "config_center_overlay" in metadata:
        source = run / CONFIG_CENTER_FASM
    root = xadc_database_for_run(run, source, root, metadata.get("xadc_overlay"))
    database = Database(str(root), metadata["part"])
    stats, assignments = inventory(run, database, metadata["part"], metadata.get("ram36_ecc_fasm"),
                                   compensation, metadata.get("mmcm_fractional_power"), metadata.get("mmcm_fractional_counter"),
                                   config_center)
    bitstream = run / "design.bit"
    frames = run / "design.frames"
    assembled = bitstream.is_file() and bitstream.stat().st_size > 0
    report = {
        "build": metadata,
        "status": {
            "openxc7_assembly": "bitstream-generated" if assembled else "incomplete",
            "project_encoder": "pending",
            "hardware": "pending",
        },
        "inputs_sha256": manifest(run / "inputs.sha256"),
        "artifacts_sha256": manifest(run / "artifacts.sha256"),
        "features": stats,
        "frame_audit": audit_frames(frames, assignments) if assembled else None,
        "routed_luts": routed_luts(run),
        "nextpnr_fmax_mhz": json.loads((run / "timing.json").read_text()).get("fmax", {})
        if (run / "timing.json").is_file() else {},
    }
    if args.codec and assembled:
        report["status"]["project_codec"] = check_bitstream(args.codec.resolve(strict=True), bitstream)
    (run / "build-ledger.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"Inventoried {stats['unique_feature_instances']} enabled feature instances.")
    print(f"Project X-Ray provided {stats['bit_mapping']} direct mappings and "
          f"{stats['no_direct_bits']} no-direct-bit entries. Missing: {stats['missing_mapping']}.")


if __name__ == "__main__":
    main()
