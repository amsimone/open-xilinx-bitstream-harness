#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 2 ]]; then
    printf 'Usage: %s <open timing probe build> <verified Vivado replay>\n' "$0" >&2
    exit 2
fi
project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
build=$(realpath -e -- "$1")
replay=$(realpath -e -- "$2")
toolchain=$(realpath -e -- "${OPENXC7:-$HOME/openxc7}")
vivado_bin=${VIVADO_BIN:-"$HOME/2026.2/Vivado/bin/vivado"}
mkdir -p -- "$project/runs"
run=$(mktemp -d -- "$project/runs/timing-fixed-route.XXXXXXXX")
printf 'Writing fixed-route timing artifacts to %s\n' "$run"
cd -- "$run"

"$toolchain/bin/nextpnr-xilinx" --chipdb "$(OPENXC7=$toolchain python3 "$project/openxc7/xc7target.py" chipdb "$(awk -F '\t' '$1 == "part" {print $2}' "$build/build.tsv")")" \
    --json "$build/synthesized.json" --xdc "$build/constraints.xdc" --seed 1 \
    --write resynth-routed.json --report fitted-baseline.json --fasm resynth.fasm --sdf open.sdf > nextpnr-build.log 2>&1
"$vivado_bin" -mode batch -source "$project/vivado/timing_fixed_route.tcl" \
    -tclargs "$replay/replay.dcp" > native.log 2>&1
python3 "$project/openxc7/verify-timing-fixed-route.py" "$build" "$replay" "$run" > comparison.json
printf 'Fixed-route timing comparison ready at %s\n' "$run/comparison.json"
