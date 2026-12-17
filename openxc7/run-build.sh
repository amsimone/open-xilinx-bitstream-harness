#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 4 || ! $3 =~ ^[a-zA-Z_][a-zA-Z0-9_]*$ || ! $4 =~ ^[0-9]+$ ]]; then
    printf 'Usage: %s <Verilog file> <XDC file> <top module> <nextpnr seed>\n' "$0" >&2
    exit 2
fi
rtl=$(realpath -e -- "$1")
constraints=$(realpath -e -- "$2")
fixed_routes_file=${OPEN_FIXED_ROUTES:+$(realpath -e -- "$OPEN_FIXED_ROUTES")}
top=$3
seed=$4
project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
toolchain=$(realpath -e -- "${OPENXC7:-$HOME/openxc7}")
export PATH="$toolchain/bin:/usr/bin:/bin"

# XC7_PART selects the target part (see openxc7/xc7target.py). The default is the Basys 3 part.
part=${XC7_PART:-xc7a35tcpg236-1}
export OPENXC7=$toolchain
chipdb=$(python3 "$project_dir/openxc7/xc7target.py" chipdb "$part")
database=$(python3 "$project_dir/openxc7/xc7target.py" database "$part")
test -s "$chipdb"
part_file="$database/$part/part.yaml"
mkdir -p -- "$project_dir/runs"
run_dir=$(mktemp -d -- "$project_dir/runs/open-$top.XXXXXXXX")
printf 'Writing open build artifacts to %s\n' "$run_dir"
cd -- "$run_dir"

cp -- "$rtl" source.v
cp -- "$constraints" constraints.xdc

vivado_on_path=false
if command -v vivado >/dev/null; then
    vivado_on_path=true
fi
{
    printf 'part\t%s\ntop\t%s\nseed\t%s\n' "$part" "$top" "$seed"
    printf 'vivado_on_path\t%s\n' "$vivado_on_path"
    printf 'yosys\t%s\n' "$(yosys -V)"
    printf 'nextpnr\t%s\n' "$(nextpnr-xilinx --version 2>&1)"
    printf 'prjxray\t%s\n' "$(git -C "$toolchain/src/prjxray" rev-parse HEAD)"
    printf 'prjxray_db\t%s\n' "$(git -C "$database" rev-parse HEAD)"
} > build.tsv
# OPEN_FIXED_ROUTES names a nextpnr --fixed-routes file (net and pip per line) that locks chosen
# routing before router2 completes the rest. Directed routing probes use it.
# The stock binary crashes on nodal wires in that path, so such builds use nextpnr-xilinx-fixedroutes,
# built from the same source with openxc7/nextpnr-fixed-routes-nodal-wires.patch applied.
fixed_routes=()
nextpnr=nextpnr-xilinx
if [[ -n $fixed_routes_file ]]; then
    cp -- "$fixed_routes_file" fixed-routes.txt
    fixed_routes=(--fixed-routes fixed-routes.txt)
    nextpnr=nextpnr-xilinx-fixedroutes
    printf 'fixed_routes\t%s\n' "$(wc -l < fixed-routes.txt)" >> build.tsv
    printf 'nextpnr_binary\t%s\n' "$(sha256sum < "$(command -v "$nextpnr")" | cut -d' ' -f1)" >> build.tsv
fi
# NEXTPNR_PIP_BLACKLIST_TILE names pips (TILE.DST.SRC per line) the router must not use in those tiles.
blacklist=()
if [[ -n ${NEXTPNR_PIP_BLACKLIST_TILE:-} ]]; then
    cp -- "$NEXTPNR_PIP_BLACKLIST_TILE" pip-blacklist-tile.txt
    export NEXTPNR_PIP_BLACKLIST_TILE=$run_dir/pip-blacklist-tile.txt
    blacklist=(pip-blacklist-tile.txt)
    printf 'pip_blacklist_tile\t%s\n' "$(wc -l < pip-blacklist-tile.txt)" >> build.tsv
fi
sha256sum -- source.v constraints.xdc "$chipdb" "$part_file" ${fixed_routes[@]:+fixed-routes.txt} \
    ${blacklist[@]:+"${blacklist[@]}"} > inputs.sha256

trap 'printf "Open build failed in %s. See %s\n" "$stage" "$run_dir" >&2' ERR
stage=synthesis
# Pre-mapped netlists with tens of thousands of placed primitives can set OPEN_SYNTH_ABC9=0, which
# keeps ABC9 from boxing every primitive. Plain ABC still maps the remaining generic logic.
abc_flag=-abc9
if [[ ${OPEN_SYNTH_ABC9:-1} == 0 ]]; then
    abc_flag=
    printf 'synth_abc9\tdisabled\n' >> build.tsv
fi
yosys -p "synth_xilinx -flatten $abc_flag -arch xc7 -top $top; write_json synthesized.json" source.v > yosys.log 2>&1
stage=place-and-route
"$nextpnr" --chipdb "$chipdb" --xdc constraints.xdc --json synthesized.json \
    --seed "$seed" "${fixed_routes[@]}" --write routed.json --report timing.json --fasm design.fasm > nextpnr.log 2>&1
stage=frame-assembly
assembly_database=$database
assembly_fasm=design.fasm
definitions="${BITSTREAM_DEFINITIONS:-$project_dir/../open-xilinx-bitstream-definitions}/devices/$part"
if grep -Eq '^[LR]IOB33_X[0-9]+Y[0-9]+\.(DIFF\.DQS_BIAS|IOB_Y[01]\.TMDS_33\.IN_DIFF)([[:space:]]|$)' design.fasm; then
    assembly_database=$("$toolchain/venv/bin/python" "$project_dir/openxc7/differential_input_corrections.py" \
        "$run_dir" "$assembly_database" "$definitions/basys3-io-differential-input.json")
    hash=$(sha256sum -- differential-input-artix7/overlay.json)
    printf 'differential_input_overlay\t%s\n' "${hash%% *}" >> build.tsv
fi
if grep -Eq '"EN_ECC_(READ|WRITE)"[[:space:]]*:[[:space:]]*"TRUE"' routed.json; then
    "$toolchain/venv/bin/python" "$project_dir/openxc7/ram36_ecc_fasm.py" "$run_dir" "$database" "$part"
    if [[ -f ram36-ecc.fasm ]]; then
        hash=$(sha256sum -- ram36-ecc.fasm)
        printf 'ram36_ecc_fasm\t%s\n' "${hash%% *}" >> build.tsv
    fi
fi
fractional_mmcm=false
if grep -Eq '^CMT_TOP_L_LOWER_B_X106Y9\.MMCME2_ADV\.(CLKOUT0|CLKFBOUT)_CLKOUT2_FRAC_EN\[0\]' design.fasm; then
    fractional_mmcm=true
    "$toolchain/venv/bin/python" "$project_dir/openxc7/mmcm_fractional_power_fasm.py" \
        "$run_dir" "$definitions/basys3-mmcm-fractional-power.json"
    if [[ -f mmcm-fractional-power/manifest.json ]]; then
        hash=$(sha256sum -- mmcm-fractional-power/manifest.json)
        printf 'mmcm_fractional_power\t%s\n' "${hash%% *}" >> build.tsv
    fi
fi
if grep -Eq '"IOSTANDARD"[[:space:]]*:[[:space:]]*"(LVDS_25|RSDS_25|PPDS_25|MINI_LVDS_25|DIFF_HSTL_I|DIFF_HSTL_II|DIFF_SSTL15|DIFF_SSTL15_R)"' routed.json; then
    assembly_database=$("$toolchain/venv/bin/python" "$project_dir/openxc7/differential_output_corrections.py" \
        "$run_dir" "$assembly_database" "$definitions")
    if [[ -f differential-artix7/overlay.json ]]; then
        hash=$(sha256sum -- differential-artix7/overlay.json)
        printf 'differential_overlay\t%s\n' "${hash%% *}" >> build.tsv
    fi
fi
if grep -Eq '"(USE_MULT"[[:space:]]*:[[:space:]]*"NONE|USE_SIMD"[[:space:]]*:[[:space:]]*"FOUR12)"' routed.json; then
    assembly_database=$("$toolchain/venv/bin/python" "$project_dir/openxc7/dsp_arithmetic_corrections.py" \
        "$run_dir" "$assembly_database" "$definitions/basys3-dsp-arithmetic-mode-model.json")
    if [[ -f dsp-arithmetic-artix7/overlay.json ]]; then
        hash=$(sha256sum -- dsp-arithmetic-artix7/overlay.json)
        printf 'dsp_overlay\t%s\n' "${hash%% *}" >> build.tsv
    fi
fi
if grep -Fq 'SLICEM_X0.DOUTMUX.MC31' design.fasm; then
    assembly_database=$("$toolchain/venv/bin/python" "$project_dir/openxc7/prjxray_corrections.py" \
        "$run_dir" "$assembly_database" "$definitions/basys3-slicem-mc31-mux.json")
    hash=$(sha256sum -- prjxray-artix7/overlay.json)
    printf 'prjxray_overlay\t%s\n' "${hash%% *}" >> build.tsv
fi
if grep -Eq '^[LR]IOI3(_TBYTESRC)?_X[0-9]+Y[0-9]+\.IDELAY_Y[01]\.IDELAY_TYPE_VAR_LOAD_PIPE([[:space:]]|$)' design.fasm; then
    assembly_database=$("$toolchain/venv/bin/python" "$project_dir/openxc7/idelay_pipeline_corrections.py" \
        "$run_dir" "$assembly_database" "$definitions/basys3-idelay-variable-modes.json")
    hash=$(sha256sum -- idelay-artix7/overlay.json)
    printf 'idelay_pipeline_overlay\t%s\n' "${hash%% *}" >> build.tsv
fi
if grep -Eq '^(CMT_TOP_L_LOWER_B_X106Y(9|61)\.CMT_L_LOWER_B_CLK_PERF|HCLK_CMT_L_X106Y(26|78)\.HCLK_CMT_MUX_PHSR_PERFCLK)' design.fasm; then
    assembly_database=$("$toolchain/venv/bin/python" "$project_dir/openxc7/mmcm_performance_clock_corrections.py" \
        "$run_dir" "$assembly_database" "$definitions")
    if [[ -f mmcm-performance-artix7/overlay.json ]]; then
        hash=$(sha256sum -- mmcm-performance-artix7/overlay.json)
        printf 'mmcm_performance_overlay\t%s\n' "${hash%% *}" >> build.tsv
    fi
fi
if grep -Eq '"COMPENSATION"[[:space:]]*:[[:space:]]*"ZHOLD"' routed.json; then
    assembly_database=$("$toolchain/venv/bin/python" "$project_dir/openxc7/mmcm_compensation_corrections.py" \
        "$run_dir" "$assembly_database" "$definitions/basys3-mmcm-buffered-compensation.json")
    if [[ -f mmcm-compensation-artix7/overlay.json ]]; then
        assembly_fasm=mmcm-compensation-artix7/compensation.fasm
        hash=$(sha256sum -- mmcm-compensation-artix7/overlay.json)
        printf 'mmcm_compensation_overlay\t%s\n' "${hash%% *}" >> build.tsv
    fi
fi
if [[ $fractional_mmcm == true ]]; then
    "$toolchain/venv/bin/python" "$project_dir/openxc7/mmcm_fractional_counter_fasm.py" \
        "$run_dir" "$assembly_fasm" "$definitions/basys3-mmcm-fractional-counter.json"
    if [[ -f mmcm-fractional-counter/manifest.json ]]; then
        assembly_fasm=mmcm-fractional-counter/counter.fasm
        hash=$(sha256sum -- mmcm-fractional-counter/manifest.json)
        printf 'mmcm_fractional_counter\t%s\n' "${hash%% *}" >> build.tsv
    fi
fi
if grep -Eq '"type"[[:space:]]*:[[:space:]]*"(ICAP_ICAP|DNA_PORT_DNA_PORT)"' routed.json; then
    assembly_database=$("$toolchain/venv/bin/python" "$project_dir/openxc7/config_center_assembly.py" \
        "$run_dir" "$assembly_fasm" "$assembly_database" "$definitions/basys3-config-center.json")
    if [[ -f config-center-artix7/overlay.json ]]; then
        assembly_fasm=config-center-artix7/assembled.fasm
        hash=$(sha256sum -- config-center-artix7/overlay.json)
        printf 'config_center_overlay\t%s\n' "${hash%% *}" >> build.tsv
    fi
fi
if grep -q '^MONITOR_BOT_X46Y79\.XADC\.IN_USE$' "$assembly_fasm"; then
    assembly_database=$("$toolchain/venv/bin/python" "$project_dir/openxc7/xadc_assembly.py" \
        "$run_dir" "$assembly_fasm" "$assembly_database" "$definitions")
    hash=$(sha256sum -- xadc-artix7/overlay.json)
    printf 'xadc_overlay\t%s\n' "${hash%% *}" >> build.tsv
fi
fasm2frames --part "$part" --db-root "$assembly_database" "$assembly_fasm" > design.frames 2> fasm2frames.log
stage=bitstream-generation
xc7frames2bit --part_file "$part_file" --part_name "$part" --frm_file design.frames \
    --output_file design.bit > xc7frames2bit.log 2>&1
stage=artifact-check
test -s design.bit
sha256sum -- build.tsv synthesized.json routed.json timing.json design.fasm design.frames design.bit > artifacts.sha256
printf 'Open build complete in %s\n' "$run_dir"
