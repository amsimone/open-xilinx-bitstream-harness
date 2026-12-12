#!/usr/bin/env bash
set -euo pipefail

project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
vivado_bin=${VIVADO_BIN:-"$HOME/2026.2/Vivado/bin/vivado"}
mkdir -p -- "$project_dir/runs"
run_dir=$(mktemp -d -- "$project_dir/runs/timing-probe.XXXXXXXX")
printf 'Writing timing artifacts to %s\n' "$run_dir"
cd -- "$run_dir"

"$vivado_bin" -mode batch -source "$project_dir/vivado/timing_probe.tcl"

for artifact in paths.tsv timing.rpt launch0.rpt launch1.rpt route-status.rpt routed.dcp slow.sdf fast.sdf; do
    if [[ ! -s "$artifact" ]]; then
        printf 'Missing timing artifact %s\n' "$artifact" >&2
        exit 1
    fi
done
sha256sum -- "$project_dir"/vivado/{timing_probe.tcl,timing_probe.v,basys3.xdc} > inputs.sha256
sha256sum -- paths.tsv timing.rpt launch*.rpt route-status.rpt routed.dcp slow.sdf fast.sdf > artifacts.sha256
printf 'Timing fixture ready in %s\n' "$run_dir"
