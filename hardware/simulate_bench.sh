#!/bin/bash
# Simulate the testbenches of block_bench.py with the models of a Vivado installation: simulate_bench.sh <Vivado folder> <run folder> [jobs]
# Each testbench is split by variant, because one simulation of all of them is slow and stops at the first error of a model.
export vivado=$1
here=$(cd "$(dirname "$0")" && pwd)
for block in "$2"/*/; do (cd "$block" && python3 "$here/split_bench.py"); done
one() {
  cd "$1" && "$vivado/bin/xvlog" tb.v "$vivado/../data/verilog/src/glbl.v" > xvlog.txt 2>&1 && "$vivado/bin/xelab" -L unisims_ver -L secureip tb glbl -s tb -timescale 1ps/1ps > xelab.txt 2>&1 &&
    timeout "${LIMIT:-500}" "$vivado/bin/xsim" tb -runall -log xsim.txt > /dev/null 2>&1 || echo "$1 failed"
  rm -rf xsim.dir
}
export -f one
ls -d "$2"/*/split/* | xargs -P "${3:-6}" -I{} bash -c 'one {}'
