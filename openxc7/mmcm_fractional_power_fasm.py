#!/usr/bin/env python3
"""Complete the measured power-register settings for active fractional MMCM counters."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from prjxray_corrections import PART, digest


TILE = "CMT_TOP_L_LOWER_B_X106Y9"
POWER = f"{TILE}.MMCME2_ADV.POWER_REG_POWER_REG_POWER_REG"
ENABLES = {f"{TILE}.MMCME2_ADV.{output}_CLKOUT2_FRAC_EN" for output in ("CLKOUT0", "CLKFBOUT")}
EVIDENCE = "mmcm-fractional-power"
MANIFEST = f"{EVIDENCE}/manifest.json"
FRAGMENT = "power.fasm"
DEFINITION = "basys3-mmcm-fractional-power.json"


def enabled(path):
    import fasm

    return {(field.feature, field.start or 0)
            for line in fasm.parse_fasm_filename(str(path)) if line.set_feature
            for field in fasm.canonical_features(line.set_feature)}


def wanted(definition, source):
    if not any((feature, 0) in source for feature in ENABLES):
        return set()
    record = json.loads(definition.read_text())
    if (record["status"] != "controlled-mmcm-fractional-power-verified" or record["part"] != PART
            or record["tile"] != TILE or record["site"] != "MMCME2_ADV_X1Y0"
            or record["integer_power_register"] != "0100" or record["fractional_power_register"] != "9900"
            or record["fractional_power_bits"] != [11, 12, 15]):
        raise ValueError("Expected the verified fractional MMCM power register for the Basys 3 site")
    installed = {index for name, index in source if name == POWER}
    if 8 not in installed or not installed <= {8, 11, 12, 15}:
        raise ValueError("The open MMCM power register differs from the measured baseline")
    return {(POWER, index) for index in record["fractional_power_bits"]}


def read_evidence(run, expected):
    root = run / EVIDENCE
    manifest = run / MANIFEST
    record = json.loads(manifest.read_text())
    copy = root / DEFINITION
    fragment = root / FRAGMENT
    if (digest(manifest) != expected or record["part"] != PART or record["definition_sha256"] != digest(copy)
            or record["fasm_sha256"] != digest(fragment)):
        raise ValueError("The saved fractional power settings changed")
    return copy, enabled(fragment)


def verify_fragment(run, source, expected):
    manifest = run / MANIFEST
    if expected is None:
        if manifest.exists():
            raise ValueError("Missing fractional MMCM power correction hash")
        return set()
    definition, added = read_evidence(run, expected)
    required = wanted(definition, source)
    if not added or not added <= required or not required <= source:
        raise ValueError("The fractional power FASM differs from the verified register values")
    return added


def prepare(run, definition):
    path = run / "design.fasm"
    source = enabled(path)
    required = wanted(definition, source)
    manifest = run / MANIFEST
    if manifest.exists():
        saved, added = read_evidence(run, digest(manifest))
        if digest(saved) != digest(definition) or not added or not added <= required:
            raise ValueError("The build already uses a different fractional power correction")
    else:
        added = required - source
        if not added:
            return
        with TemporaryDirectory(prefix=".fractional-mmcm-", dir=run) as temporary:
            stage = Path(temporary) / EVIDENCE
            stage.mkdir()
            (stage / DEFINITION).write_bytes(definition.read_bytes())
            (stage / FRAGMENT).write_text("".join(f"{name}[{index}]\n" for name, index in sorted(added)))
            record = {"part": PART, "definition_sha256": digest(stage / DEFINITION),
                      "fasm_sha256": digest(stage / FRAGMENT)}
            (stage / "manifest.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
            try:
                stage.rename(run / EVIDENCE)
            except OSError:
                if not manifest.is_file():
                    raise
                saved, concurrent = read_evidence(run, digest(stage / "manifest.json"))
                if concurrent != added or digest(saved) != digest(definition):
                    raise ValueError("Concurrent assembly selected different fractional power settings")
    missing = required - source
    if not missing <= added:
        raise ValueError("Additional fractional power fields are missing from the saved build")
    if missing:
        with TemporaryDirectory(prefix=".fractional-fasm-", dir=run) as temporary:
            stage = Path(temporary) / "design.fasm"
            stage.write_text(path.read_text().rstrip("\n") + "\n" +
                             "".join(f"{name}[{index}]\n" for name, index in sorted(missing)))
            stage.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("definition", type=Path)
    args = parser.parse_args()
    prepare(args.run, args.definition)


if __name__ == "__main__":
    main()
