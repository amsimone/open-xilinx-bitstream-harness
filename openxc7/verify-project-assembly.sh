#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 2 ]]; then
    printf 'Usage: %s <open build run> <xc7-bitstream binary>\n' "$0" >&2
    exit 2
fi
run=$(realpath -e -- "$1")
codec=$(realpath -e -- "$2")
toolchain=$(realpath -e -- "${OPENXC7:-$HOME/openxc7}")
project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
part=$(awk -F '\t' '$1 == "part" {print $2}' "$run/build.tsv")
part_file=$(OPENXC7=$toolchain python3 "$project_dir/openxc7/xc7target.py" part-yaml "$part")
output=$(mktemp -d -- "$run/encoder.XXXXXXXX")

"$toolchain/venv/bin/python" "$project_dir/openxc7/export-part-layout.py" "$part_file" "$output/layout.txt"
"$codec" assemble "$output/layout.txt" "$run/feature-ledger.tsv" "$output/project.bin"
"$codec" payload "$run/design.bit" "$output/reference.bin"
cmp -- "$output/project.bin" "$output/reference.bin"
sha256sum -- "$output/layout.txt" "$run/feature-ledger.tsv" "$output/project.bin" "$output/reference.bin" > "$output/artifacts.sha256"
printf 'Project encoder matches the OpenXC7 payload byte for byte in %s\n' "$output"
