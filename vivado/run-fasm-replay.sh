#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 1 || $# -gt 4 ]]; then
    printf 'Usage: %s <open build run> [--readable-edif] [--exact-lookups] [--allow-lut-count-over-part-limit]\n' "$0" >&2
    exit 2
fi
build=$(realpath -e -- "$1")
shift
replay_options=()
exact_lookups=false
for option in "$@"; do
    case "$option" in
        --readable-edif) replay_options+=(readable-edif) ;;
        --exact-lookups) replay_options+=(exact-lookups); exact_lookups=true ;;
        # Dense probes touch more LUT sites than the xc7a35t licence count. The die has the sites, and the
        # check only counts cells, so this turns Vivado's UTLZ-1 count error into a logged warning.
        --allow-lut-count-over-part-limit) replay_options+=(allow-lut-count-over-part-limit) ;;
        *) printf 'Unknown replay option %s\n' "$option" >&2; exit 2 ;;
    esac
done
replay_args=()
if (( ${#replay_options[@]} )); then
    replay_args=(-tclargs "${replay_options[@]}")
fi
project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
toolchain=$(realpath -e -- "${OPENXC7:-$HOME/openxc7}")
vivado=${VIVADO_BIN:-$HOME/2026.2/Vivado/bin/vivado}
fasm_source="$project/tools/fasm2bels"
# The part comes from the open build. Each part needs its own fasm2bels connection database; fasm2bels
# builds it on first use. The PUDC_B control is derived from the part's package pins.
part=$(awk -F '\t' '$1 == "part" {print $2}' "$build/build.tsv")
export OPENXC7=$toolchain XC7_PART=$part
database=$(python3 "$project/openxc7/xc7target.py" database "$part")
patch="$project/vivado/fasm2bels-basys3.patch"

output=$(mktemp -d -- "$project/runs/fasm-replay.XXXXXXXX")
printf 'Writing fixed-route replay to %s\n' "$output"
cd -- "$output"
trap 'printf "Replay failed in %s\n" "$output" >&2' ERR
test "$(git -C "$fasm_source" rev-parse HEAD)" = bafbcd8727e0807d6a620d1cf5dd151111c4a322
git -C "$fasm_source" apply --check --reverse "$patch"
cp -- "$patch" fasm2bels-local.patch

# Both BUFG inputs appear as sinks in the device model. The fixtures use I0, in either half of the device.
export PYTHONPATH="$fasm_source:$toolchain/src/prjxray"
"$project/tools/fasm2bels-venv/bin/python" -m fasm2bels.fasm2bels \
    --db_root "$database" --part "$part" --allow_orphan_sinks \
    --connection_database "$project/tools/fasm2bels-$part.sqlite" \
    --fasm_file "$build/design.fasm" --input_xdc "$build/constraints.xdc" \
    --top replay --verilog_file replay.v --xdc_file replay.tcl > fasm2bels.log 2>&1
# RAMB18 output-register clocks (REGCLK*, RDRCLK on the FIFO18 site) and their BRAM_CLK feeds stay unrouted
# without DO*_REG; fasm2bels masks those sinks after reporting them. The frame comparison still checks the result.
# An IDDR or ODDR with a constant-zero reset leaves its SR pin unrouted, a FIXED IDELAYE2 its clock and an SDR ISERDESE2 its CLKB.
if grep '^// ERROR' fasm2bels.log | grep -vE 'CLK_BUFG_(BOT|TOP)_R_X[0-9]+Y[0-9]+(/CLK_BUFG_BUFGCTRL[0-9]+_I1\)|_BUFGCTRL_X0Y[0-9]+_I1 not found)$' \
        | grep -vE '(/BRAM_CLK[01]_[0-9]\)|/BRAM_(RAMB18|FIFO18)_REGCLK(ARDRCLK|B)\)|_RAMB18_X[0-9]+Y[0-9]+_(REGCLKARDRCLK|REGCLKB|RDRCLK) not found)$'\
        | grep -vE '(/IOI_CTRL[01]_[01]\)|/IOI_[IO]LOGIC[01]_SR\)|_[IO]LOGIC_X[0-9]+Y[0-9]+_SR not found)$' \
        | grep -vE '(/IOI_CLK1_[01]\)|/IOI_IDELAY[01]_C\)|_IDELAY_X[0-9]+Y[0-9]+_C not found)$' \
        | grep -vE '(/IOI_ILOGIC[01]_CLKB\)|_ILOGIC_X[0-9]+Y[0-9]+_CLKB not found)$'; then
    printf 'The replay has an unexpected orphaned sink.\n' >&2
    exit 1
fi
sed -i 's/^set_property FIXED_ROUTE \$route \$net$/if {[string trim $route] ne {}} { set_property FIXED_ROUTE $route $net }/' replay.tcl
python3 "$project/vivado/prepare_wide_mux_replay.py"
if [[ $exact_lookups == true ]]; then
    mv replay.tcl replay-original.tcl
    python3 "$project/vivado/prepare_replay_lookups.py" replay-original.tcl replay.tcl
fi

python3 "$project/openxc7/pudc-b-fasm.py" "$database/$part/package_pins.csv" "$build/design.fasm" > pudc-b.fasm
cat "$build/design.fasm" pudc-b.fasm > pudc.fasm
"$toolchain/bin/fasm2frames" --part "$part" --db-root "$database" pudc.fasm > pudc.frames 2> pudc.log
"$toolchain/bin/xc7frames2bit" --part_file "$database/$part/part.yaml" --part_name "$part" \
    --frm_file pudc.frames --output_file pudc.bit >> pudc.log 2>&1
"$vivado" -mode batch -source "$project/vivado/replay_fasm.tcl" "${replay_args[@]}" > vivado-console.log 2>&1
printf 'Fixed-route replay complete in %s\n' "$output"
