#!/usr/bin/env bash
set -euo pipefail

project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
vivado_bin=${VIVADO_BIN:-"$HOME/2026.2/Vivado/bin/vivado"}
run_root="$project_dir/runs"
mkdir -p -- "$run_root"
run_dir=$(mktemp -d -- "$run_root/lut-probe.XXXXXXXX")
printf 'Writing Vivado artifacts to %s\n' "$run_dir"
cd -- "$run_dir"

"$vivado_bin" -mode batch -source "$project_dir/vivado/lut_probe.tcl"

for fixture in baseline variant; do
    for artifact in routed.dcp lut_probe.bit lut_probe.bin lut_probe.ll lut_probe.ebd; do
        test -s "$fixture/$artifact" || {
            printf 'Missing or empty artifact: %s/%s\n' "$fixture" "$artifact" >&2
            exit 1
        }
    done
done

if cmp -s baseline/lut_probe.bin variant/lut_probe.bin; then
    printf 'Expected distinct configuration payloads after changing INIT.\n' >&2
    exit 1
fi

sha256sum -- "$project_dir"/vivado/{lut_probe.tcl,lut_probe.v} "${XC7_XDC:-$project_dir/vivado/basys3.xdc}" > inputs.sha256
sha256sum -- experiment.tsv tile-grid.tsv route-status.rpt timing.rpt {baseline,variant}/* > artifacts.sha256
printf 'Vivado fixture pair ready in %s\n' "$run_dir"
