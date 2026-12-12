#!/usr/bin/env bash
set -euo pipefail

if (( $# < 1 || $# > 3 )); then
    printf 'Usage: %s <baseline routed.dcp> [different SLICEL site ["I0:A1 I1:A4"]]\n' "$0" >&2
    exit 2
fi
checkpoint=$(realpath -e -- "$1")
shift
project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
vivado_bin=${VIVADO_BIN:-"$HOME/2026.2/Vivado/bin/vivado"}
mkdir -p -- "$project_dir/runs"
run_dir=$(mktemp -d -- "$project_dir/runs/lut-sweep.XXXXXXXX")
printf 'Writing LUT sweep artifacts to %s\n' "$run_dir"
cd -- "$run_dir"

"$vivado_bin" -mode batch -source "$project_dir/vivado/lut_sweep.tcl" -tclargs "$checkpoint" "$@"

variants=(baseline flip0 flip1 flip2 flip3 holdout board-reference)
for variant in "${variants[@]}"; do
    if [[ ! -s "$variant/lut_probe.bit" || ! -s "$variant/lut_probe.bin" ]]; then
        printf 'Missing bitstream for %s\n' "$variant" >&2
        exit 1
    fi
done

sha256sum -- "$checkpoint" "$project_dir/vivado/lut_sweep.tcl" > inputs.sha256
sha256sum -- experiment.tsv "${variants[@]/%//lut_probe.bit}" "${variants[@]/%//lut_probe.bin}" > artifacts.sha256
if (( $# >= 1 )); then
    sha256sum -- relocated.dcp >> artifacts.sha256
fi
printf 'LUT sweep ready in %s\n' "$run_dir"
