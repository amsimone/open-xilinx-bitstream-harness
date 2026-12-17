#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 2 ]]; then
    printf 'Usage: %s <MC31 definition JSON> <xc7-bitstream binary>\n' "$0" >&2
    exit 2
fi
definition=$(realpath -e -- "$1")
codec=$(realpath -e -- "$2")
project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
toolchain=$(realpath -e -- "${OPENXC7:-$HOME/openxc7}")
export OPENXC7=$toolchain
part=${XC7_PART:-xc7a35tcpg236-1}
db=$(python3 "$project_dir/openxc7/xc7target.py" database "$part")
python="$toolchain/venv/bin/python"
mkdir -p -- "$project_dir/runs"
run=$(mktemp -d -- "$project_dir/runs/mc31-fasm-correction.XXXXXXXX")
printf 'Writing MC31 assembly evidence to %s\n' "$run"
cd -- "$run"

"$python" - "$definition" <<'PY'
import json
from pathlib import Path
import sys

cases = json.loads(Path(sys.argv[1]).read_text())["verified_cases"]["a5ff"]["sites"]
features = [f"{row['tile']}.SLICEM_X0.{pip.split('/')[1].replace(':', '.')}"
            for row in cases.values() for pip in row["site_pips"]]
Path("design.fasm").write_text("\n".join(sorted(features)) + "\n")
PY

corrected=$("$python" "$project_dir/openxc7/prjxray_corrections.py" "$run" "$db" "$definition")
"$toolchain/bin/fasm2frames" --part "$part" --db-root "$db" design.fasm > upstream.frames 2> upstream.log
"$toolchain/bin/fasm2frames" --part "$part" --db-root "$corrected" design.fasm > design.frames 2> assembly.log
for name in upstream design; do
    "$toolchain/bin/xc7frames2bit" --part_file "$db/$part/part.yaml" --part_name "$part" \
        --frm_file "$name.frames" --output_file "$name.bit" > "$name-bitgen.log" 2>&1
done
{
    printf 'part\t%s\ntop\tmc31_fasm_probe\nseed\t0\n' "$part"
    printf 'prjxray_db\t%s\n' "$(git -C "$db" rev-parse HEAD)"
    hash=$(sha256sum -- prjxray-artix7/overlay.json)
    printf 'prjxray_overlay\t%s\n' "${hash%% *}"
} > build.tsv
sha256sum -- design.fasm "$definition" > inputs.sha256
sha256sum -- build.tsv design.fasm design.frames design.bit > artifacts.sha256
"$python" "$project_dir/openxc7/build-ledger.py" "$run" --codec "$codec"
bash "$project_dir/openxc7/verify-project-assembly.sh" "$run" "$codec"

PYTHONPATH="$project_dir/vivado" "$python" - "$definition" "$toolchain" <<'PY'
import json
from pathlib import Path
import sys

from compare_fasm_replay import position
from lut_bank import PART, digest
from verify_lut_sweep import decode_bits
import xc7target

definition, tools = map(Path, sys.argv[1:])
cases = json.loads(definition.read_text())["verified_cases"]["a5ff"]["sites"]
expected = {coord: value for row in cases.values() for coord, value in row["assignments"].items()}
part = xc7target.part_yaml(tools, PART)
observed = {name: {position(coord) for coord in decode_bits(tools / "bin/bitread", part, Path(f"{name}.bit"))}
            for name in ("upstream", "design")}
wrong = {coord for coord, value in expected.items() if (coord in observed["upstream"]) != bool(value)}
if (len(wrong) != 2 or any((coord in observed["design"]) != bool(value) for coord, value in expected.items())
        or observed["upstream"] ^ observed["design"] != wrong or wrong - observed["upstream"]):
    raise ValueError("The corrected MC31 assembly did not clear exactly the two spurious bits")
result = {
    "scope": "FASM assembly of the isolated MC31 and A5FF input settings measured by Vivado",
    "checked_positions": len(expected), "upstream_incorrect_positions": sorted(wrong), "corrected_mismatches": [],
    "correction_definition_sha256": digest(definition), "overlay_manifest_sha256": digest(Path("prjxray-artix7/overlay.json")),
    "bitstream_sha256": {name: digest(Path(f"{name}.bit")) for name in observed},
}
Path("comparison.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
print(f"Corrected FASM matches all {len(expected)} reference fields and clears only the two spurious bits")
PY
