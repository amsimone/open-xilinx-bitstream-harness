#!/usr/bin/env bash
# Counter round for one 7-series board record: open build, feature ledger, project encoder check,
# fixed-route Vivado replay, clock-rebuffer and PLL-load controls, and the replay comparison.
#
# Usage: openxc7/board-round.sh <board> <xc7-bitstream binary>
# The board's pins and part come from boards/<board>.json. Run output goes to runs/targets/<board>/.
# VIVADO_BIN selects the Vivado launcher (for example a script that queues jobs on a shared machine).
# Summarize the result with openxc7/summarize-board-round.py <board>.
set -euo pipefail
if [[ $# != 2 ]]; then
    printf 'Usage: %s <board> <xc7-bitstream binary>\n' "$0" >&2
    exit 2
fi
board=$1
project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
codec=$(realpath -e -- "$2")
cd "$project"
vivado=${VIVADO_BIN:-$HOME/2026.2/Vivado/bin/vivado}
python=${OPENXC7:-$HOME/openxc7}/venv/bin/python
part=$(python3 openxc7/board-xdc.py --part "$board")
target=$project/runs/targets/$board
mkdir -p "$target/counter"
python3 openxc7/board-xdc.py "$board" clk 'led[0]' 'led[1]' 'led[2]' 'led[3]' > "$target/counter/blinky.xdc"

XC7_PART=$part ./openxc7/run-build.sh openxc7/blinky.v "$target/counter/blinky.xdc" top 1 | tee "$target/counter/build.out"
build=$(sed -n 's/^Writing open build artifacts to //p' "$target/counter/build.out")
printf 'build=%s\n' "$build" > "$target/counter/paths"
"$python" openxc7/build-ledger.py "$build" --codec "$codec"
./openxc7/verify-project-assembly.sh "$build" "$codec"
VIVADO_BIN=$vivado ./vivado/run-fasm-replay.sh "$build" | tee "$target/counter/replay.out"
replay=$(sed -n 's/^Fixed-route replay complete in //p' "$target/counter/replay.out")
printf 'replay=%s\n' "$replay" >> "$target/counter/paths"

control() {  # <directory> <driver> [target]
    rm -rf "$1"
    mkdir -p "$1"
    (cd "$1" && "$vivado" -mode batch -nojournal -source "$project/vivado/$2" -tclargs "$replay/replay.dcp" ${3:-} > vivado.log 2>&1)
}
compare() {
    local args=()
    for directory in "$target"/clock-cmt*-blinky; do args+=(--cmt "$directory"); done
    "$python" vivado/compare_fasm_replay.py "$build" "$replay" --clock "$target/clock-rebuffer-blinky" "${args[@]}"
}
rm -rf "$target"/clock-cmt*-blinky
control "$target/clock-rebuffer-blinky" clock_rebuffer_probe.tcl
control "$target/clock-cmt-blinky" clock_cmt_probe.tcl
compare
# The open flow may use a regional clock row in another clock region: load the PLL in each such tile's region.
for tile in $(awk -F '\t' 'NR == 1 {for (i = 1; i <= NF; i++) h[$i] = i; next}
        $h["replay_status"] == "replay_difference_open" && $1 ~ /^HCLK_CMT/ {split($1, a, "."); print a[1]}' \
        "$replay/replay-feature-evidence.tsv" | sort -u); do
    control "$target/clock-cmt-$tile-blinky" clock_cmt_probe.tcl "$tile"
done
compare
