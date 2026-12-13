# Open Xilinx bitstream harness

The [design notes](docs/open-xilinx-bitstream-toolchain-design-notes.md) set the goal of reproducing Vivado bitstreams byte for byte and building a device database with traceable experimental evidence. The first milestone uses the Artix-7 `xc7a35tcpg236-1`. The same full part is used by the local openXC7 chip database and the Digilent Basys 3. Vivado **2026.2, SW build 6713330**, is the reference for this machine.

## Repositories

- **`open-xilinx-bitstream-harness`** holds the reusable experiment specifications and generators, Vivado drivers, extraction and correlation code, and validation checks. The checked-in LUT fixture is a reusable regression input.
- **`open-xilinx-bitstream-definitions`** holds the bitstream format, canonical device and feature mappings, their schema and provenance, and the Rust library that reads and writes them. This harness snapshot verifies definitions commit `70c73ccebff2706f527da256270565c9cc075a4d`.

Put generated fixtures, checkpoints, reports, logs, and run-specific scripts under `runs/`. Use `scratch/` for one-off scripts and `tools/` for downloaded dependencies and caches. Keep reusable generators and experiment inputs in Git so another checkout can reproduce the runs.

The [project verification skill](.agents/skills/xc7-bitstream-verification/SKILL.md) defines how to scope experiments, count coverage, distinguish mapped positions from unobserved ones, and close a milestone.

## Build ledger

Build the clocked Basys 3 fixture in a fresh directory using Yosys, nextpnr, and Project X-Ray.

```sh
./openxc7/run-build.sh vivado/timing_probe.v vivado/basys3.xdc timing_probe 1
~/openxc7/venv/bin/python openxc7/build-ledger.py <run-directory> \
  --codec ../open-xilinx-bitstream-definitions/target/debug/xc7-bitstream
```

The generated `feature-ledger.tsv` lists enabled FASM feature instances, their Project X-Ray resolution, and their frame assignments. It records bank-wide STEPDOWN features added by `fasm2frames` as `assembler-derived`. The `build-ledger.json` report records reproducible inputs and checks whether those assignments explain the assembled frame data. The [clocked build record](builds/basys3-timing-probe-seed1.json) tracks fixed-route Vivado comparisons, controlled feature sweeps, encoder checks, and board verification.

For a directed routing check, run `vivado/directed_route_sweep.tcl` in a fresh run directory with the replay checkpoint, exact net, input mux wire, and number of alternate routes. The first test uses `CLBLL_L_X2Y2_SLICE_X1Y2_BQ[0]` and `INT_L_X2Y2/IMUX_L11`. The driver checks that the selected PIP is present and that Vivado preserved other routes and cell placements. Use `vivado/verify_directed_routes.py predict <run> <open-build> <replay>` in the OpenXC7 environment to record predicted set and clear positions before decoding the alternate bitstreams. The `verify` command checks each entire decoded frame image against its prediction. [AMD directed routing commands](https://docs.amd.com/r/en-US/ug904-vivado-implementation/Using-the-find_routing_path-Command-to-Create-Directed-Routing-Constraints)

For grouped input-mux checks, run `vivado/imux_bank.py <vivado-sites.tsv> <baseline-directory>` to prepare the default 48 fixed pairs. The generator accepts `--per-group <count>` and `--exclude <previous-placements.json>` for independent transfers. In the baseline directory, source `vivado/imux_bank_baseline.tcl` with the Basys 3 XDC. In a fresh route directory, source `vivado/imux_bank_routes.tcl` with the baseline checkpoint, its `targets.tsv`, and the number of routing rounds. Supply a previous `selected.tsv` as the optional fourth argument to start after its last round and skip its selections. The driver checks endpoint placement, unrelated nets, and node ownership before saving each checkpoint. Run `vivado/verify_imux_bank.py predict <baseline-directory> <route-directory>` before sourcing `vivado/imux_bank_bitstreams.tcl` in the route directory. Use `verify` to compare the resulting complete frame sets with the saved predictions.

Use `vivado/rank_imux_choices.py <targets.tsv> <device-positions.tsv.gz> <output.tsv>` to prioritize input choices whose predicted changes touch unresolved essential positions or positions without controlled or corroborating evidence. Pass the resulting table as the fifth argument to `vivado/imux_bank_routes.tcl`, using `-` as the fourth argument when starting a fresh sweep. Vivado still checks each alternative for reachability and resource conflicts. The verification record binds the ranking table used for the run.

When an alternate route changes a bidirectional PIP, run `vivado/normalize_routing_pips.tcl` in Vivado with the baseline checkpoint and the route directory before predicting frames. It uses the direction of travel in each checkpoint's routed nets and preserves the original PIP lists for verification.

The frame predictor also handles routed paths through unused LUTs. It derives the pass-through INIT from the traversed LUT input and includes the `O6` selection when the path uses the slice output mux.

Use `openxc7/generate-routing-probe.py <output.v>` to generate the larger routed fixture. The default generates six independent 128-lane groups for `routing_probe`. Set `--tap-seed` to generate different within-group connections before ranking candidate builds. The dense replay records include the seeds, the generated RTL digest, the fixed-route Vivado comparison, and the controls used for the clock fields. [Seed 21 build](builds/basys3-clustered-routing-probe-seed21.json) · [Seed 29 transfer](builds/basys3-clustered-routing-probe-seed29.json) · [Seed 31 1,024-lane build](builds/basys3-clustered-routing-probe-seed31.json)

Run `openxc7/rank-build-coverage.py <device-positions.tsv.gz> <open-build> ...` to prioritize compiled builds for replay. It ranks named frame positions against the current ledger and accounts for overlap between candidates. The fixed-route comparisons supply the matching Vivado evidence. The records include the selection scores and checked frame positions. [Seed 61 replay](builds/basys3-clustered-routing-probe-seed61.json) · [Seed 53 replay](builds/basys3-clustered-routing-probe-seed53.json) · [Seed 59 replay](builds/basys3-clustered-routing-probe-seed59.json) · [All build records](builds/)

Use `vivado/clock_cmt_probe.tcl <checkpoint> 1` to reproduce the right-hand PLL load in the upper clock region exercised by seed 41. The existing lower-region fixture uses argument `0` or the default. Pass each control directory with its own `--cmt` argument to `vivado/compare_fasm_replay.py`.

For a single-ended I/O check, run `vivado/io_standard_sweep.tcl` with the same timing probe checkpoint. Use `vivado/verify_io_standards.py <run> <checkpoint>` in the OpenXC7 environment to check the two combined standard and slew settings against the measured single changes. Supply `--essential-unmapped <essential-unmapped.tsv>` to check whether any changed positions overlap a pending essential role.

For the differential output slot check, use a routed `vivado/io_differential_output_probe.v` fixture and a tab-separated case table with the columns `case`, `mode0`, `mode1`, `mode2`, and `mode3`. Run `vivado/io_differential_output_slots.tcl` with the checkpoint and table. Use `vivado/verify_io_differential_slots.py predict <baseline-bitstream> <extraction-directory> <held-out-directory>` before generating the held-out mixtures, then run `verify` with the same arguments. Use `vivado/transfer_io_differential_slots.py predict <verified-bank-14-record> <bank-34-directory>` and its `verify` phase for the independent Bank 34 fixture.

The open build applies the measured differential output cases during frame assembly. It matches the routed output pins and standard combination against the pinned definitions, adds the local selector and bank settings to a per-build database, and records the original nextpnr FASM. The [assembly comparison](builds/basys3-io-differential-slots-assembly.json) checks five measured mixtures through both the normal OpenXC7 build and the Rust encoder. Run `openxc7/verify-differential-assembly.py <open-baseline> <open-mixture> <definition> <case>` after the two builds and encoder check to reproduce a comparison.

Use `vivado/verify_true_differential_baseline.py` to reproduce the absolute IOB fields and the input-side selector for these true differential fixtures. The open build applies the measured baseline to the verified layouts. Pass `--true-baseline <baseline-record>` to the assembly verifier to check the absolute output fields alongside the full frame changes. [Absolute true differential assembly](builds/basys3-io-true-differential-absolute-assembly.json)

For pseudo-differential outputs, build the same fixture with `DIFF_HSTL_I` on all four pairs. Use W5 for the Bank 14 fixture clock and N17 for Bank 34. The definitions identify the pair pins in case-table order. Use `vivado/io_differential_output_slots.tcl` to generate the four uniform Bank 14 cases `hstl-i`, `hstl-ii`, `sstl15`, and `sstl15-r`. Run `vivado/verify_io_pseudo_differential.py predict <held-out-run> <checkpoint> --uniform <uniform-run>` before generating the Bank 14 mixtures, then run `verify` with the same arguments. Use `--model <verified-bank-14-record>` in both phases for the Bank 34 mixtures. The [comparison record](builds/basys3-io-pseudo-differential-output.json) includes both controlled experiments and the essential-position audit.

The open build applies the measured absolute IOB output fields for the verified pseudo-differential cases. Use `vivado/verify_pseudo_differential_encoding.py` with the two verified definitions and the Vivado bitstreams to reproduce those fields. Use `openxc7/verify-differential-assembly.py` with the bank definition and `--encoding <absolute-output-record>` to check the open assembly. The [assembly record](builds/basys3-io-pseudo-differential-output-assembly.json) covers six mixtures and both baselines.

Use `vivado/dsp_arithmetic_bank.py prepare <vivado-sites.tsv> <run>` for the DSP arithmetic pilot. Build the generated `bank.v`, then run `vivado/sweep_hardblock_attributes.tcl` with its checkpoint, `DSP48E1`, and `matrix.tsv`. Run the arithmetic script's `verify` phase with the same inventory and run. Add `--model <verified-pilot-record> --batch 1` or `--batch 2` for the two independent transfers. The normal open build uses the measured multiplier assignment and completes the shared FOUR12 setting. The [DSP assembly comparison](builds/basys3-dsp-arithmetic-assembly.json) verifies the generated frame deltas and Rust payloads.

For an input delay and DDR capture check, build `vivado/idelay_iddr_probe.v` with `vivado/hardblock_probe.tcl`, `vivado/basys3.xdc`, top `idelay_iddr_probe`, and primitive and site `IDELAYE2 IDELAY_X0Y11`. From the same run directory, pass `reference.dcp` to `vivado/idelay_iddr_sweep.tcl`. Use `vivado/verify_idelay_iddr.py <run> --essential-unmapped <essential-unmapped.tsv>` to check the five delay tap pairs and the held-out tap, performance, and capture settings.

For a LUT2 check, use `openxc7/predict-build-lut.py` with the OpenXC7 Python environment on a generated ledger to record the expected mask per truth-table entry before running Vivado. The Vivado sweep accepts a destination site and physical pin pair. Run `openxc7/verify-build-lut.py` with the build directory, verified mapping, and prediction to test the corresponding bits in the open-generated bitstream. [FASM feature semantics](https://fasm.readthedocs.io/en/latest/specification/introduction.html)

Run `openxc7/verify-project-assembly.sh <run-directory> <xc7-bitstream-binary>` to assemble the ledger with the Rust encoder and compare its raw payload byte for byte with OpenXC7. The second encoder fixture is the [Basys 3 counter](builds/basys3-blinky-seed3.json). Build it with `./openxc7/run-build.sh openxc7/basys3-blinky.v openxc7/basys3-blinky.xdc top 3` and generate its ledger with the same commands.

`vivado/verify_configuration_crc.py <new-output-directory> <xc7-bitstream-binary> --pair <crc-off.bit> <crc-on.bit>` compares both payloads from a single routed Vivado reference. The existing LUT sweep writes a pair to `baseline/lut_probe.bit` and `board-reference/lut_probe.bit`.

### Device coverage

Run `~/openxc7/venv/bin/python openxc7/inventory-device.py <new-output-directory>` to enumerate all FARs and frame words for the Basys 3 part. Use repeated `--build <run>`, `--replay <build-run> <vivado-replay-run>`, and `--controlled <accepted-record>` options to add evidence. `--vivado-reference <bitstream>` adds observed set bits from a separate Vivado fixture. `--field-comparison <accepted-record>` adds positions cross-checked between an inventoried build and reference. `--vivado-sites <site-inventory-run>` records the visible part-specific sites and their placement restrictions. Generate that inventory with `vivado/inventory_sites.tcl` using a routed checkpoint of the part.

Use `~/openxc7/venv/bin/python openxc7/reproduce-device-coverage.py <accepted-device-coverage.json> runs <new-output-directory>` to regenerate a checked-in coverage snapshot from its original run artifacts and adjacent definition records. The harness resolves files by their recorded hashes, so the generated run directory names can change. It also compares every field of the regenerated summary with the accepted snapshot.

The device summary uses the union of physical frame positions. Its compressed word ledger records ECC, X-Ray candidates, open-build assignments, observed sets, Vivado matches, controlled experiments, and unexplained differences. Tile rows are hardware windows and can overlap. A bit outside a window or without a candidate is still in scope until evidence supports an exclusion. Routing, bitstream headers, configuration registers, stream integrity, and physical verification have additional gates.

The summary's `observations` counts cover set positions across the recorded builds and references. They identify which set positions still need independent verification and which also lack a Project X-Ray candidate. Use the essential-bit mask and unobserved-position count to track the remaining work on positions outside that observed set.

The generated `int-routing-templates.tsv` lists the directed INT_L and INT_R choices in Project X-Ray and counts the physical tiles and clock rows where a fixed-route build replay verified each choice. Use it to identify untested routing choices and target follow-up builds. The device position count measures the verified physical coordinates.

Run `vivado/inventory_routing.tcl` with a routed checkpoint and selected tile names, then pass its `vivado-pips.tsv` to `openxc7/inventory-routing.py` in the OpenXC7 Python environment. The [routing sample](builds/basys3-routing-sample.json) records the six tested tile instances. Choices without a named X-Ray assignment are candidates for a routing experiment, since a separate feature or implicit connection can account for the choice.

Use `vivado/write_essential_bits.tcl` with a routed checkpoint to export Vivado's essential-bit files. `vivado/audit_essential_bits.py <essential.bit> <device-positions.tsv.gz> <new-output-directory>` checks the EBC contents against the decoded CLB, I/O and clock frames before applying the EBD mask. The report identifies positions marked essential without a named or controlled role, including positions that are clear in the reference. Include the report directory with `--essential-audit` when updating the device ledger. [AMD essential-bit file generation](https://docs.amd.com/r/en-US/pg036_sem/Creating-the-External-Memory-Programming-File-for-SSI-Devices)

`vivado/io_controls.tcl` varies LVCMOS33 drive, slew, and input pulls from the timing-probe replay checkpoint. Run `vivado/verify_io_controls.py <sweep-run> <replay.dcp>` in the OpenXC7 Python environment to compare the decoded frames, including the held-out combination. Pass `--essential-unmapped <essential-unmapped.tsv>` to measure which of the open essential roles the sweep exercised.

### LUT6 INIT banks

Use `vivado/lut_bank.py <vivado-sites.tsv> <new-output-directory> --pilot` in the OpenXC7 Python environment to generate a LUT bank covering each CLB tile type and configuration row. Omit `--pilot` for the full site inventory. From each batch directory, source its `lut_bank_sweep.tcl` in Vivado with the path to `vivado/basys3.xdc` and the argument `prepare`. The driver fixes every LUT and all six input pins, routes the design, and saves `bank.dcp`. Source the driver again with only the XDC argument to write the coded patterns.

Run `vivado/verify_lut_bank.py extract <pilot-directory>` in the OpenXC7 environment to recover the mapping. For each transfer batch, run `verify_lut_bank.py predict <batch-directory> --model <lut-init-model.json>` before writing bitstreams, then run `verify_lut_bank.py verify` with the same arguments. The verifier checks the pin map and full decoded frame data for the held-out pattern. Transfer batches also compare all ten coded patterns with their predicted frame images.

`vivado/verify_routed_lut6.py predict <open-build-directory> <lut-init-model.json> <new-output-directory>` applies the physical mapping to a normal open build, including its input permutations and shared input nets. Use its `verify` mode with the same arguments and optional `--vivado <replay.bit>` to compare both bitstreams. The routing probe in `openxc7/basys3-routing-probe.v` uses `openxc7/basys3-hardblocks.xdc`. The held-out open builds use nextpnr seeds 7 and 19.

### Flip-flop INIT and slice clock banks

Use `vivado/ff_init_bank.py <vivado-sites.tsv> <new-output-directory> --pilot` in the OpenXC7 Python environment. Omit `--pilot` and use `--batch-size 2038` to split the full slice inventory into four batches. In each batch directory, source its generated `ff_init_bank_sweep.tcl` with the path to `vivado/basys3.xdc`. The driver places every FDRE on its requested BEL and checks that all nine bitstreams use the same placement and routing.

Use `vivado/verify_ff_init_bank.py extract <pilot-batch>` to recover the local signed INIT and clock inversion masks. For each transfer, use `vivado/verify_ff_init_bank.py predict <batch> --model <ff-init-bank-model.json>` before running Vivado and `verify` after it runs. The verifier checks every coded pattern and the held-out combination against full decoded frame differences.

Use `vivado/verify_routed_ff_init.py predict <open-build> <ff-init-bank-model.json> <new-output-directory>` to derive INIT and clock polarity from the packed FDRE cells and their placed BELs. Run `verify` with the same arguments and `--vivado <replay.bit>` to compare both programming files. The timing probe and the routing probes with seeds 7 and 19 each have a model verification result in their build record.

### Synchronous flip-flop reset values

Reuse the routed INIT banks as references. Run `vivado/verify_ff_reset_bank.py prepare <init-bank> <reset-run>` in the OpenXC7 environment. From the reset run directory, source `vivado/ff_reset_bank_sweep.tcl` in Vivado with the INIT bank directory and the generated `reset-plan.tsv`. The sweep swaps FDRE and FDSE on the same BELs, keeps INIT at zero and checks that each net uses its original physical PIPs. [Vivado netlist editing commands](https://docs.amd.com/r/en-US/ug904-vivado-implementation/Netlist-Modifying-Commands)

Run `verify_ff_reset_bank.py extract <init-bank> <reset-run>` to derive the role by BEL from the coded pilot. For each full bank, use the same `prepare` and `verify` arguments with `--model <ff-reset-bank-model.json>`. The transfer checks both the all-set case and a per-cell held-out mix against the complete decoded frame image. The same reset model works with `verify_routed_ff_init.py` for the routed FDRE and FDSE instances in the `ff_reset_pair` OpenXC7 fixture.

### Differential input controls

Source `vivado/io_differential_sweep.tcl` from a fresh run directory with the positive, negative and output package pins. The Basys 3 pilot uses V16, V17 and V3. Verify the fixed-route termination and input-power controls with `vivado/verify_io_differential.py <run>`. Pass `--model` to compare the relative control positions with another verified site on the same IOB tile type. Pass `--essential-unmapped` to check the changed positions against pending essential roles.

For single-ended SSTL15 split termination, copy `vivado/io_sstl_probe.v` to a fresh run directory as `probe.v` and source `vivado/io_sstl_termination.tcl` there. Use `vivado/verify_io_sstl_termination.py <run> --essential-unmapped <essential-unmapped.tsv>` to verify the per-pin and shared bank effects against the combined frame image. [AMD IN_TERM property](https://docs.amd.com/r/en-US/ug912-vivado-properties/IN_TERM)

For bidirectional split termination, build `vivado/io_buffer_disable_probe.v` with `vivado/hardblock_probe.tcl`, `vivado/io_buffer_disable_pins.xdc`, and top `io_buffer_disable_probe`. Source `vivado/io_buffer_disable_sweep.tcl` in the run directory. Use `vivado/verify_io_buffer_disable.py <run> --essential-unmapped <essential-unmapped.tsv>` to compare the two mixed per-pin settings with the predicted frame images. The fixture also compares all three `USE_IBUFDISABLE` settings under the same physical routing. Vivado reports that it ignores `INTERNAL_VREF` on the two HR banks in this fixture. [AMD IOBUF_INTERMDISABLE primitive](https://docs.amd.com/r/2026.1-English/ug953-vivado-7series-libraries/IOBUF_INTERMDISABLE)

### PCI33_3 and output serialization

Source `vivado/io_standard_census.tcl` with the timing-probe replay checkpoint to reproduce the Bank 14 survey that identified PCI33_3 changes. `vivado/verify_io_pci.py prepare <run> <checkpoint> --fixture timing --essential-unmapped <essential-unmapped.tsv>` records the individual port changes and the combined cases. Add `--census <census-run>` to both the `prepare` and `verify` commands to cross-check the images from the survey. In the run directory, source `vivado/io_pci_sweep.tcl` with the checkpoint and `plan.tsv`, then use the verifier's `verify` mode with the same arguments.

Use `--fixture routing --model <timing-model.json>` for the seed 7 routing probe replay to predict known port transitions and measure the other ports. Use `--fixture bidir` for the checkpoint built by `vivado/hardblock_probe.tcl` with `vivado/io_pci_bidir_probe.v`, `vivado/io_pci_bidir_pins.xdc`, and top `pci_bidir_probe`. All three fixtures check held-out combinations against the complete decoded frame data. `vivado/verify_pci_assembly.py <open-build> <replay-run> <routing-sweep> <xc7-bitstream-binary> <new-output-directory>` applies the measured transitions to the original open-build ledger and compares the resulting frame differences against Vivado.

For the E19 OSERDESE2 sweep, copy `vivado/io_oserdes_probe.v` and `vivado/io_oserdes_pins.xdc` into a fresh run directory as `probe.v` and `pins.xdc`. Source `vivado/io_oserdes_sweep.tcl` there and use `vivado/verify_io_oserdes.py <run> --essential-unmapped <essential-unmapped.tsv>` to check the initial, reset, and tristate mode settings. [AMD OSERDESE2 primitive](https://docs.amd.com/r/2026.1-English/ug953-vivado-7series-libraries/OSERDESE2)

For the V16 and V17 ISERDESE2 sweep, build `vivado/io_iserdes_probe.v` with `vivado/hardblock_probe.tcl`, `vivado/io_iserdes_pins.xdc`, and top `iserdes_probe`. Source `vivado/io_iserdes_sweep.tcl` from that run directory, then use `vivado/verify_io_iserdes.py <run> --essential-unmapped <essential-unmapped.tsv>` to check initial and reset values, clock enables, and dynamic inversion. An independent combination for each input is compared against the full decoded frame data. [AMD ISERDESE2 primitive](https://docs.amd.com/r/2026.1-English/ug953-vivado-7series-libraries/ISERDESE2)

For single-site networking widths, run `vivado/verify_io_iserdes_width.py prepare <DDR-or-SDR> <new-run>`. From the `calibration` subdirectory, build its `probe.v` and `pins.xdc` using `vivado/hardblock_probe.tcl` and top `iserdes_probe`. Source its `sweep-driver.tcl` with `reference.dcp cases.tsv`. Run `predict` with the rate and run directory before repeating the Vivado commands from `transfer` for the U15 and U16 pin pair. Run `verify` to check each case's named input fields and complete frame delta. [AMD single-site ISERDESE2 widths](https://docs.amd.com/api/khub/documents/IbGcnPFe6eF19RHma_Y~IA/content#page=151)

To screen differential outputs, build `vivado/io_differential_output_probe.v` with `vivado/hardblock_probe.tcl`, `vivado/io_differential_output_pins.xdc`, and top `differential_output_probe`. From that directory, source `vivado/io_differential_output_mode.tcl` in a fresh Vivado session for each standard. Use `MINI_LVDS_25` and `TMDS_33` to reproduce the two fixed-placement, fixed-route comparisons against the LVDS_25 reference.

### RAM and DSP probes

Build `ram_probe` and `dsp_probe` from `openxc7/basys3-hardblocks.v` and `openxc7/basys3-hardblocks.xdc` with nextpnr seed 1. Run `vivado/hardblock_probe.tcl` with the same source, constraints, top, primitive and site. The accepted sites are `RAMB36_X0Y5` and `DSP48_X0Y8`.

Use `vivado/verify_dsp_pattern_reference.py <open-build> <vivado-reference>` to compare the 48-bit MASK and PATTERN properties of the two routed DSP cells against both decoded frame images.

Use `vivado/verify_dsp_pattern_sweep.py prepare <run> <reference.dcp>` to record the coded DSP pattern and mask settings. From the run directory, source `vivado/dsp_pattern_sweep.tcl` with the routed checkpoint. The verifier's `verify` mode extracts the 96 positions and checks a held-out value with pattern detection enabled and disabled.

Use `vivado/dsp_pattern_bank.py <vivado-sites.tsv> <new-run>` to prepare a pilot covering both DSP tile orientations and both DSP halves. From the run directory, source `vivado/dsp_pattern_bank_sweep.tcl` with the path to `vivado/basys3.xdc`, then run `vivado/verify_dsp_pattern_bank.py <vivado-sites.tsv> <run>` in the OpenXC7 Python environment. For each transfer, pass `--model <pilot-record.json> --batch <1-or-2>` to the generator and `--model <pilot-record.json>` to the verifier. Prepare the transfers before writing the bitstreams to record predictions for both 60-site batches. Each batch checks all-ones and independent held-out MASK and PATTERN values across the full decoded frame data.

Use `vivado/dsp_register_bank.py prepare <vivado-sites.tsv> <new-run> <bank.dcp>` with the routed DSP pattern pilot checkpoint to prepare the register and A/B cascade matrix. From that run directory, source `vivado/dsp_register_bank_sweep.tcl` with the checkpoint and `cases.tsv`, then use the Python command's `verify` mode. Repeat with `--model <register-pilot-record.json> --batch <1-or-2>` and the matching 60-site DSP checkpoint. The transfers check all four legal stage and cascade settings for each A and B input and two independently selected combinations in both batches. The checkpoints use direct inputs, PATDET, and a disabled D port. [AMD DSP48E1 register settings](https://docs.amd.com/api/khub/documents/gu4oRPFEh_Pm2uaAlfY6Kg/content#page=26)

Build `dsp_pipeline_probe` from `openxc7/basys3-dsp-pipeline.v` with `vivado/basys3.xdc` and nextpnr seed 11, then generate its build ledger. Run `vivado/verify_dsp_register_assembly.py prepare <open-build> <vivado-sites.tsv> <register-pilot-record.json> <xc7-bitstream-binary> <new-run>` to record the register positions at the routed sites. In the new run directory, source `vivado/dsp_register_reference.tcl` with the open build's `source.v`, `constraints.xdc`, and the new `placements.tsv`. Source `vivado/dsp_register_bank_sweep.tcl` there with `reference.dcp` and `cases.tsv`, then use the Python command's `verify` mode. It checks the full Vivado register delta and verifies the corrected register positions in the open encoder output.

Use `vivado/dsp_dport_bank.py prepare <vivado-sites.tsv> <new-run>` to generate the DSP preadder and D input cases. From that directory, use `vivado/hardblock_probe.tcl` with `bank.v`, `vivado/basys3.xdc`, and top `dsp_pattern_bank`. Source `vivado/sweep_hardblock_attributes.tcl` with `reference.dcp DSP48E1 cases.tsv` and use the Python command's `verify` mode. Transfers take `--model <dport-pilot-record.json> --batch <1-or-2>` in both Python modes. The mixed settings test when ADREG and DREG change frames and when disabling the D port suppresses their effect. [AMD DSP48E1 preadder settings](https://docs.amd.com/api/khub/documents/gu4oRPFEh_Pm2uaAlfY6Kg/content#page=31)

Use `vivado/ram36_output_bank.py prepare <vivado-sites.tsv> <new-run>` to generate registered, width-36 true dual port RAMB36E1 cases. Use `vivado/hardblock_probe.tcl` with `bank.v`, `vivado/basys3.xdc`, and top `ram36_output_bank`, then `vivado/sweep_hardblock_attributes.tcl` with `reference.dcp RAMB36E1 cases.tsv`. Run the Python command in `verify` mode. Pass `--model <ram-output-pilot-record.json> --batch <1-or-2>` in both Python modes to verify the output initialization, reset, write mode, and reset priority transfers. [AMD RAMB36E1 primitive](https://docs.amd.com/r/en-US/ug953-vivado-7series-libraries/RAMB36E1?contentId=oyRLxEYw4moROMifrwbzlw)

Use `vivado/ram36_width_bank.py prepare <vivado-sites.tsv> <new-run>` to generate the true-dual-port width checks for settings 1, 2, 4, 9, 18, and 36. Build `bank.v` as above, then run the hard-block sweep with `widths.tsv`. Run the width script in `predict` mode before generating the mixtures from `heldouts.tsv` in a `heldout` subdirectory. Move the resulting mixture bitstreams to the run directory and run the width script in `verify` mode. The transfer uses `--model <ram-width-pilot-record.json> --batch <1-or-2>` throughout. [AMD 7 Series Memory Resources User Guide](https://docs.amd.com/api/khub/documents/9gZGbqBxtlKXxBfkBt~lAg/content#page=36)

Use the width script in `prepare-open` mode with `--case width_mix_1` for the matching OpenXC7 fixture. Build its `bank.v` with `pins.xdc`, top `ram36_output_bank`, and seed `1`. The XDC fixes both RAM BELs. Generate the build ledger and Rust payload, then use `openxc7/verify-ram36-width-assembly.py <open-build> <pilot-model> <pilot-run> width_mix_1` to check the scoped fields against Vivado. [RAM width assembly record](builds/basys3-ram36-width-assembly.json)

Use `vivado/verify_ram36_disabled_ports.py prepare <vivado-sites.tsv> <new-run>` for the width-zero checks. This fixture leaves port A inactive at the first site and port B inactive at the second site. Use the same hard-block sweep workflow with `widths.tsv` and predict before generating the combined case from `heldouts.tsv`.

Use `vivado/verify_ram36_sdp_ecc.py prepare <vivado-sites.tsv> <new-run>` for the 72-bit simple-dual-port ECC checks. Build `probe.v` with `vivado/hardblock_probe.tcl`, `vivado/basys3.xdc`, and top `ram36_sdp_ecc_probe`. Run `vivado/sweep_hardblock_attributes.tcl` with `reference.dcp RAMB36E1 controls.tsv`. Run `predict` before using the same Tcl driver on `heldouts.tsv` from the `heldout` subdirectory, then run `verify`. The fixture ties `WEBWE` high and controls writes through `ENBWREN`.

Generate each OpenXC7 counterpart with `prepare-open --case <both_left-or-both_right>`. Build its `probe.v` with `pins.xdc` and nextpnr seed 1, then generate the feature ledger and Rust payload. Run `verify-open` against the Vivado run with the matching `--case` and `--build`. The OpenXC7 build adds the ECC FASM assignments from the routed RAMB36E1 settings. [RAM ECC assembly record](builds/basys3-ram36-sdp-ecc-assembly.json)

Build `ram36_output_probe` from `openxc7/basys3-ram36-output.v` with `vivado/basys3.xdc` and nextpnr seed 23. After generating its build ledger, run `vivado/verify_ram36_output_assembly.py overlay <open-build> <vivado-sites.tsv> <ram-output-pilot-record.json> <xc7-bitstream-binary> <new-run>` to generate `corrected-ledger.tsv` and `corrected.bin`. To reproduce the independent Vivado check, use `prepare` in place of `overlay`. In that run directory, generate the routed checkpoint with `vivado/hardblock_probe.tcl`, the open build's source and XDC, the same top, and `RAMB36E1 RAMB36_X0Y3`. Source the attribute sweep with `reference.dcp RAMB36E1 cases.tsv` and run the Python command in `verify` mode.

For RAM initialization, `vivado/ram_init_matrix.py prepare <new-run> <reference.dcp> --site <site>` records a zero pattern, 16 coded patterns, and an independent held-out pattern. In that run directory, pass the checkpoint, `sites.txt`, and `matrix.tsv` to the prepared `ram_init_sweep.tcl` in Vivado. Run `ram_init_matrix.py verify <run> <reference.dcp>` to recover the positions and check the held-out frame image. Run `verify_ram_reference.py <open-run> <vivado-reference-run> <sweep-run>` in the OpenXC7 Python environment to compare both builds' physical INIT assignments.

### SLICEM storage

Use `vivado/slicem_storage_bank.py prepare <vivado-sites.tsv> <LUT6-INIT-model.json> <new-run>` to record the storage mode assignments and INIT cases. Build `bank.v` with `vivado/hardblock_probe.tcl`, `vivado/basys3.xdc`, and top `slicem_mode_pilot`. Run `vivado/slicem_storage_sweep.tcl` in the run directory with `reference.dcp` and `cases.tsv`, then use the Python command's `verify` mode. The pilot compares `RAM`, `SRL`, and `SMALL` against Project X-Ray and derives each storage primitive's INIT layout from whole-frame changes. [AMD SLICEM distributed RAM configurations](https://docs.amd.com/r/en-US/ug474_7Series_CLB/Distributed-RAM-SLICEM-Only?section=wqr1731632454107__fig_yq3_mht_kdc)

For transfers, add `--model <storage-pilot.json> --mode <ram32-or-srl32> --batch <1-to-3>` and use top `slicem_storage_bank`. Run `vivado/slicem_ram_transfer.tcl` for RAM32 or `vivado/slicem_storage_sweep.tcl` for SRL32. Both modes use the same physical site inventory and complementary control states. The verifier checks all-ones and independently chosen INIT words in complete decoded frame images. For RAM32, the four LUTs in each slice use the same INIT word, and the verifier checks the physical layout through the frame coordinates and the routed checkpoint's RAM cell roster. Local write-enable selection, wider distributed RAMs, and cascade muxes need separate evidence.

The `openxc7/nextpnr-xilinx-lutram.patch` patch applies to nextpnr-xilinx `bc9b234634cf80756b04ad4ea5f8e7a83293c425`. It adds native single-port RAM32 packing, recognizes O6-only RAM32 groups during placement, and preserves the RAM address names in FASM INIT encoding. Apply it in a separate checkout and build the Xilinx architecture binary. Use a separate OpenXC7 root containing that binary for `openxc7/run-build.sh` so the compiler revision and artifacts can be compared with the installed toolchain.

Build `slicem_storage_probe` from `openxc7/basys3-slicem-storage.v` with `vivado/basys3.xdc` and nextpnr seed 31. Run `vivado/verify_slicem_open_storage.py prepare <open-run> <LUT6-INIT-model.json> <storage-pilot.json> <nextpnr-binary> <new-run>`. In the new run directory, source `vivado/slicem_storage_reference.tcl` with the open build's `source.v`, `constraints.xdc`, and the generated `placements.tsv`. Run the Python command in `verify` mode to compare the predicted fields in both bitstreams at the recorded placements.

The paired RAM32M regression uses `openxc7/basys3-ram32m.v`, top `ram32m_probe`, the same XDC, and nextpnr seed 29. Its Vivado reference uses `vivado/hardblock_probe.tcl` with `RAM32M SLICE_X2Y15`. Each 64-bit INIT is interleaved by output: even indices select the lower half of the physical LUT and odd indices select the upper half. The build ledger records the comparison and the encoder payload check.

For the wide RAM write-address controls, use `vivado/slicem_wide_ram.py pilot <vivado-sites.tsv> <LUT6-INIT-model.json> <new-run> --profile <0-to-2>`. Run `vivado/hardblock_probe.tcl` in each pilot directory with `wide.v`, `vivado/basys3.xdc`, and top `slicem_wide_ram`. Use `calibrate` with the same inventory and LUT model, the output model path in place of the run directory, and `--pilot-runs <profile0> <profile1> <profile2>`. The pilot determines which LUT stores each 64-bit subword and checks the Project X-Ray positions for `WA7USED` and `WA8USED`.

Use `prepare` and `verify` with the same inventory and LUT model, `--model <wide-RAM-model.json>`, `--profile <0-to-2>`, and `--batch <1-or-2>`. In each run directory, source `vivado/slicem_wide_ram.tcl` with the XDC and `cases.tsv`. The driver routes the zero-initialized bank, then changes INIT in the routed design. The verifier compares complete decoded frames against the all-ones and held-out predictions. After verifying all six runs, use `summarize` with their parent directory, the model, and `--output <device-wide-record.json>`. Name the run directories `profile0-batch1` through `profile2-batch2` so the summarizer can check that each site covered all three widths.

Build `openxc7/basys3-slicem-wide-ram.v` with the patched compiler, `vivado/basys3.xdc`, top `slicem_wide_ram`, and seed 37. Run `vivado/verify_slicem_wide_open.py prepare <open-run> <LUT6-INIT-model.json> <new-run>`. Implement the generated `source.v` in the new directory with `vivado/hardblock_probe.tcl`, the same XDC, and top `slicem_wide_ram`. Use `verify` to check the predicted physical fields in both bitstreams.

For `WEMUX.CE`, source `vivado/slicem_write_enable_sites.tcl` with the storage pilot's `reference.dcp` and `actual.tsv`. Run `vivado/verify_slicem_write_enable.py <vivado-sites.tsv> <part-definitions-dir> <LUT6-bank-root> <RAM32-bank-root> <SRL32-bank-root> <storage-pilot-run> <wemux-site-pips.tsv> <output-record.json>`. The verifier checks the pilot site routing and the bit in the accepted held-out LUT6, RAM32, and SRL32 streams.

The dedicated `WE` control uses `vivado/slicem_write_enable_probe.v` as `probe.v` and `vivado/slicem_write_enable_probe.tcl` as `run.tcl` in a fresh directory. Put the four distinct source LOCs in `sites.txt` in source order. Source `run.tcl` with the absolute paths to `vivado/hardblock_probe.tcl` and `vivado/basys3.xdc`. Supply the run directory as `--alternate` to the write-enable verifier to check the four shared- and separate-enable cases.

For the MC31 mux controls, use the three `vivado/slicem_mc31_*_probe.v` fixtures as `probe.v` in separate run directories. Put the distinct source LOCs in each `sites.txt` in source order. Source `vivado/slicem_mc31_mux_probe.tcl` with the hardblock driver and Basys 3 XDC. For the fabric and register fixtures, add `DFFMUX` as the third argument. Run `vivado/verify_mc31_mux.py <a5ff-run> <fabric-run> <register-run> <output-record.json>` to check the physical mux choices and frame assignments.

When a Basys 3 FASM build uses `DOUTMUX.MC31` in a SLICEM, the build script uses the companion definitions' verified MC31 correction in a database copy inside the build directory. The build ledger records that copy's manifest. Set `BITSTREAM_DEFINITIONS` to the definitions checkout if it lives outside the default sibling directory. Use `bash openxc7/verify-mc31-fasm.sh <mc31-mux-record.json> <codec-binary>` to reproduce the isolated correction and encoder payload check.

For SRL cascades, run `vivado/slicem_cascade.py prepare-pilot <vivado-sites.tsv> <LUT6-INIT-model.json> <storage-model.json> <new-run>`. From that directory, source `vivado/slicem_cascade_pilot.tcl` with the absolute paths to `vivado/hardblock_probe.tcl` and `vivado/basys3.xdc`. Use the Python command's `calibrate` phase with the pilot directory and `--output <cascade-model.json>` to verify the two input choices and their site routing.

Use `prepare` with `--model <cascade-model.json>` and `--batch <1-to-3>` for each cascade transfer. Source `vivado/slicem_cascade.tcl` with the XDC in the run directory. Use `verify` with the same arguments and `--direct-run <accepted-SRL32-run> --direct-record <accepted-SRL32-batch.json>` to check both mux states and the complete all-ones and held-out INIT frame images. The `prepare-mixed` and `verify-mixed` phases exercise all eight combinations of the three input muxes in each tile orientation and configuration row.

Use `summarize` with the directory containing `batch1`, `batch2`, `batch3`, and `batchmixed`, the model, and `--output <cascade-coverage.json>` to check the complete set of transfer records. To reproduce the open comparison, build `openxc7/basys3-slicem-cascade.v` with the patched compiler, top `slicem_srl_cascade`, `vivado/basys3.xdc`, and seed 41. Run `vivado/verify_slicem_cascade_open.py prepare <open-run> <LUT6-INIT-model.json> <storage-model.json> <new-run>`, source `vivado/slicem_cascade.tcl` there with the same XDC, and run the Python command in `verify` mode.

For a RAM transfer, generate parallel fixtures with `vivado/generate_ram_bank_probe.py <vivado-sites.tsv> <new-output-directory>`. Use each generated source with `vivado/hardblock_probe.tcl`, top `ram_bank_probe`, and `vivado/basys3.xdc`. Prepare each matrix with `--sites <sites.txt>` and its bank checkpoint. Run `verify_ram_bank_transfer.py predict <extraction-run> <transfer-run> <reference.dcp>` before invoking Vivado on the prepared matrix, then use its `verify` mode afterward. Both commands use the OpenXC7 Python environment.

### Fixed-route Vivado replay

Use `vivado/run-fasm-replay.sh <open-run>` for the Basys 3 fixtures. It expects FASM2BELs revision `bafbcd8727e0807d6a620d1cf5dd151111c4a322` under `tools/fasm2bels`, with `vivado/fasm2bels-basys3.patch` applied to that checkout. Install the FASM2BELs dependencies in `tools/fasm2bels-venv`. The local Python 3.13 run used PyCapnp 2.2.4 and FASM 0.0.2.post88 with the installed Project X-Ray source. The first run creates the cached part connection database. The script exports fixed routes and placement from the open FASM, replays them in Vivado, and generates the PUDC_B pull-up control with OpenXC7. [FASM2BELs](https://github.com/chipsalliance/f4pga-xc-fasm2bels)

Run each optional clock control in its own run directory with the resulting `replay.dcp` as its Tcl argument. `vivado/clock_rebuffer_probe.tcl` adds register loads in all six clock regions. `vivado/clock_cmt_probe.tcl` routes a regional clock into the right-hand PLL and records the clock spine topology. Use `python3 vivado/compare_fasm_replay.py <open-run> <replay-run> --clock <rebuffer-run> --cmt <pll-run>` to produce the per-feature TSV and summary. The comparison covers decoded frame data. Its replay and clock controls start from FASM interpreted with the pinned Project X-Ray database. The controlled LUT and flip-flop sweeps provide separate evidence for specific settings.

## Generate the first fixtures

Run the fixture generator from this directory.

```sh
./vivado/run.sh
```

The script uses `$HOME/2026.2/Vivado/bin/vivado` by default. Set `VIVADO_BIN` if the same version is installed elsewhere. Each run gets its own directory under `runs/`. Vivado synthesizes, places, and routes a small design once, then writes two fixtures from that routed design. The variant flips one truth-table entry in the LUT. Both fixtures use uncompressed configuration data with the bitstream CRC disabled for offline comparison.

Each fixture includes the `.bit` container, raw `.bin` payload, routed `.dcp`, logic locations (`.ll`), and essential bits (`.ebd`). The run also includes a tile grid export, timing and routing reports, Vivado version and part metadata, and SHA-256 manifests. The script verifies that the payloads differ and the Tcl checks that placement and routing are unchanged between fixtures. The tile grid is an initial inventory for device extraction.

The first local run exported 18,055 tiles. Project X-Ray decoded both bitstreams and found 16 set bits across four configuration frames after the LUT change. The decoded differences are recorded in `frame-bit-diff.tsv` beside the fixtures for that run.

## Verify the Basys 3 LUT sweep

Build the Rust codec in the adjacent `open-xilinx-bitstream-definitions` checkout with `cargo build --offline`. Pass `vivado/run-lut-sweep.sh` the `baseline/routed.dcp` produced by the fixture generator. It reuses that routing for four single-entry LUT mutations and an independent held-out combination. It also generates a CRC-enabled, Vivado-produced board reference whose LED follows the XOR of the first two slide switches.

Run `python3 vivado/verify_lut_sweep.py <sweep-run-directory> <path-to-xc7-bitstream>` on the sweep output. The verifier checks byte-exact round trips and raw payload extraction, reconstructs the held-out payload from the individual mutations, and uses Project X-Ray to assign frame addresses. The validated mapping and predicted raw bitstream are written into the run directory. The definitions repository keeps the small mapping and its provenance.

For a transfer run, use `vivado/predict_lut_transfer.py` to write the expected frame coordinates and masks from an accepted source mapping and Project X-Ray tile geometry. Pass the destination site as the second argument to `vivado/run-lut-sweep.sh`. The driver moves the LUT and reroutes while preserving and checking the effective physical input-pin mapping. Pass the prediction file to `vivado/verify_lut_sweep.py` with `--prediction` to check it and emit the destination tile's coverage ledger.

Run `python3 vivado/verify_lut_init_matrix.py <sweep-run-directory> <accepted-mapping.json> <path-to-xc7-bitstream>` to check the rest of the LUT2 truth tables at a transfer-verified site. The script binds the checkpoint and baseline mutations to the accepted mapping by hash, records predictions for the remaining `INIT` values, and compares whole raw bitstreams after Vivado independently generates them from the same routed checkpoint. The run directory holds the predictions and the verification report.

## Generate a clocked timing reference

Run `./vivado/run-timing-probe.sh` for the Basys 3 register-to-LUT-to-register fixture at 100 MHz. The run includes the routed checkpoint, detailed setup and hold reports, per-path delay and slack in `paths.tsv`, and slow/fast SDF exports for comparison against the same routing in an open timing model.

## Local tools

| Tool | Use |
| --- | --- |
| Vivado 2026.2 | Generate reference files and query the device and timing model. |
| Rust and Cargo 1.85.1 | Develop the standalone packet and frame library. |
| OpenJDK 21 and RapidWright 2026.2.0-beta | Open Artix-7 device models and work with routed checkpoints. The verified standalone JAR is in `tools/`. |
| `~/openxc7` | Existing nextpnr-xilinx, Project X-Ray utilities and database, and Artix-7 chip database. Run `source ~/openxc7/env.sh` when using these tools. |
| Yosys, Z3, openFPGALoader | Existing synthesis, solver and hardware programming tools. |

The existing Project X-Ray checkout is at `c9f02d8576042325425824647ab5555b1bc77833` and its reference database at `a90f27c1caefee5276f47440f4c730b50519a86f`. The nextpnr-xilinx build is `bc9b234`. Use the reference database to score mappings after a blind run. Keep raw run records so each claimed mapping can be traced back to Vivado evidence.

Set `RAPIDWRIGHT_PATH="$PWD/tools/rapidwright-data"` when using the RapidWright JAR from the project directory. The local cache already contains the Artix-7 target device model. Put `$HOME/2026.2/Vivado/bin` on `PATH` when reading checkpoints so RapidWright can call the pinned Vivado build to export readable EDIF when needed. This worked on the first routed fixture. [RapidWright release](https://github.com/Xilinx/RapidWright/releases/tag/v2026.2.0-beta)

Vivado warns that Debian 13 is outside its supported host OS list. The local installation has an active license for synthesis on the selected part.

## Hardware

Vivado can implement the exact FPGA part, generate programming files, and export timing reports with no board attached. Those files are enough to begin parsing, software round-trip tests, and controlled bitstream comparisons. Physical hardware is needed to program and read back a device, exercise I/O under real conditions, and measure silicon timing. One Basys 3 is sufficient for the first physical check on this exact part. See [AMD’s programming and debugging guide](https://docs.amd.com/r/en-US/ug908-vivado-programming-debugging) and [Digilent’s board pin definitions](https://github.com/Digilent/vivado-boards/blob/master/new/board_files/basys3/C.0/part0_pins.xml).
