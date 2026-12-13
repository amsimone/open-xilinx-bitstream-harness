#!/usr/bin/env python3
"""Encode the measured zero-phase fractional MMCM counter waveforms."""

import argparse
from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from mmcm_fractional_power_fasm import TILE, enabled
from prjxray_corrections import PART, digest


SITE = "MMCME2_ADV_X1Y0"
PREFIX = f"{TILE}.MMCME2_ADV."
PARAMETERS = {"CLKOUT0": ("CLKOUT0_DIVIDE_F", "CLKOUT5"), "CLKFBOUT": ("CLKFBOUT_MULT_F", "CLKOUT6")}
EVIDENCE = "mmcm-fractional-counter"
MANIFEST = f"{EVIDENCE}/manifest.json"
ASSEMBLED = f"{EVIDENCE}/counter.fasm"
DEFINITION = "basys3-mmcm-fractional-counter.json"
STATUS = "controlled-mmcm-fractional-counter-verified"


def counter_fields(counter, eighths):
    integer, frac = divmod(eighths, 8)
    if not frac or integer < 2:
        raise ValueError("Expected an MMCM fractional setting of at least 2.125")
    odd = integer % 2
    mode = 8 * odd + frac
    _, auxiliary = PARAMETERS[counter]
    return {
        f"{counter}_CLKOUT1_HIGH_TIME": (6, integer // 2 - int(mode <= 8)),
        f"{counter}_CLKOUT1_LOW_TIME": (6, integer // 2 - int(mode <= 9)),
        f"{counter}_CLKOUT2_EDGE": (1, odd),
        f"{counter}_CLKOUT2_FRAC": (3, frac),
        f"{counter}_CLKOUT2_FRAC_EN": (1, 1),
        f"{counter}_CLKOUT2_FRAC_WF_R": (1, int(1 <= mode <= 8)),
        f"{auxiliary}_CLKOUT2_FRACTIONAL_FRAC_WF_F": (1, int(2 <= mode <= 9 or eighths == 17)),
        f"{auxiliary}_CLKOUT2_FRACTIONAL_PHASE_MUX_F": (3, 4 * odd + frac // 2),
    }


def zero_phase(parameters, name):
    return Decimal(parameters.get(f"{name}_PHASE", "0")) == 0 and parameters.get(f"{name}_USE_FINE_PS", "FALSE") == "FALSE"


def changes_for_build(run, source, definition):
    active = enabled(source)
    build, = json.loads((run / "routed.json").read_text())["modules"].values()
    mmcms = [cell for cell in build["cells"].values() if cell["type"] == "MMCME2_ADV_MMCME2_ADV"
             and cell["attributes"].get("NEXTPNR_BEL") == f"{SITE}/MMCME2_ADV"]
    if not mmcms:
        return {}, set()
    mmcm, = mmcms
    parameters = mmcm["parameters"]
    rules = json.loads(definition.read_text())
    if (rules["status"], rules["part"], rules["site"], rules["tile"]) != (STATUS, PART, SITE, TILE):
        raise ValueError("Expected the accepted fractional waveform record for the Basys 3 site")
    replacement = {}
    for counter, (parameter, auxiliary) in PARAMETERS.items():
        if (PREFIX + f"{counter}_CLKOUT2_FRAC_EN", 0) not in active:
            continue
        if not zero_phase(parameters, counter) or not zero_phase(parameters, auxiliary):
            continue
        if counter == "CLKOUT0" and Decimal(parameters.get("CLKOUT0_DUTY_CYCLE", "0.5")) != Decimal("0.5"):
            continue
        eighths = Decimal(parameters[parameter]) * 8
        lower, upper = rules["eighths_range"][counter]
        if not lower <= eighths <= upper or eighths != int(eighths):
            continue
        fields = counter_fields(counter, int(eighths))
        for field, (width, value) in fields.items():
            field = PREFIX + field
            occupied = sum(1 << bit for bit in range(width) if (field, bit) in active)
            if value != occupied:
                replacement[field] = width, value
    added = {(field, bit) for field, (width, value) in replacement.items()
             for bit in range(width) if value & (1 << bit) and (field, bit) not in active}
    return replacement, added


def corrected_text(source, replacement):
    result = []
    for line in source.read_text().splitlines(keepends=True):
        field = line.partition("[")[0].partition(" ")[0].strip()
        if field not in replacement:
            result.append(line)
    for field, (width, value) in sorted(replacement.items()):
        if value:
            result.append(f"{field}[{width - 1}:0] = {width}'b{value:0{width}b}\n")
    return "".join(result)


def verify(run, source, expected):
    manifest = run / MANIFEST
    if expected is None:
        if manifest.exists():
            raise ValueError("Missing fractional MMCM waveform manifest hash")
        return set()
    record = json.loads(manifest.read_text())
    definition = run / EVIDENCE / DEFINITION
    assembled = run / ASSEMBLED
    if (digest(manifest) != expected or record["part"] != PART or record["source_sha256"] != digest(source)
            or record["definition_sha256"] != digest(definition) or record["assembled_sha256"] != digest(assembled)):
        raise ValueError("The fractional waveform assembly inputs changed")
    replacement, added = changes_for_build(run, source, definition)
    if not replacement or corrected_text(source, replacement) != assembled.read_text():
        raise ValueError("The assembled MMCM waveform differs from the verified model")
    return added


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "source", "definition"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    run, source, definition = args.run, args.source, args.definition
    replacement, _ = changes_for_build(run, source, definition)
    manifest = run / MANIFEST
    if manifest.exists():
        if digest(definition) != digest(run / EVIDENCE / DEFINITION):
            raise ValueError("The build already uses a different fractional waveform model")
        verify(run, source, digest(manifest))
    elif replacement:
        with TemporaryDirectory(prefix=".mmcm-counter-", dir=run) as temporary:
            stage = Path(temporary) / EVIDENCE
            stage.mkdir()
            copy = stage / DEFINITION
            copy.write_bytes(definition.read_bytes())
            fasm = stage / Path(ASSEMBLED).name
            fasm.write_text(corrected_text(source, replacement))
            record = {"part": PART, "source_sha256": digest(source), "definition_sha256": digest(copy),
                      "assembled_sha256": digest(fasm)}
            metadata = stage / "manifest.json"
            metadata.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
            try:
                stage.rename(run / EVIDENCE)
            except OSError:
                if not manifest.is_file():
                    raise
                verify(run, source, digest(metadata))


if __name__ == "__main__":
    main()
