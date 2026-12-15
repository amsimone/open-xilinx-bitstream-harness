# Basys 3 project handoff

Checkpoint from 15 December 2026. The goal is to build an open implementation flow for the Basys 3 Artix-7 `xc7a35tcpg236-1`, starting with Project X-Ray and checking new evidence against the installed Vivado 2026.2 SW build 6713330. Full Vivado replacement also requires placement, routing, timing analysis, and board validation.

## Where the project stands

| Area | Result |
| --- | --- |
| Reproduced device ledger | **8,948,459 of 17,408,352 data positions have independent evidence (51.40%)**. The denominator excludes 70,304 frame ECC positions. The snapshot records 229 observed set positions without an assigned explanation, 5,591 essential flags without a verified role, and 8,060,312 unobserved data positions. These counts describe different ledger categories. All 229 unexplained positions are shared PHASER configuration in frames `151c` and `151d` of both regions. |
| Fabric routing | All 7,272 named and 216 implicit Project X-Ray INT choices have evidence at one or more placements. Seeds 225 and 226 completed native repair and replay after making three physically equivalent switches explicit in each. All 1,592 and 1,848 fixed nets respectively passed with zero unexplained frame differences. Both are in the reproduced ledger. Eleven more ranked 25-lane candidates (seeds 230, 231, 233, 235, 236, 237, 240, 243, 250, 251 and 252) also replayed with zero unexplained frame differences and added 419,611 positions. Most of the remaining gap is INT routing beside INTERFACE, BRAM, IO and GTP/PCIe tiles. Dense probes from `openxc7/generate-dense-routing-probe.py` add far more per replay: d5 (A/B LUTs) and d6 (C/D LUTs) each fill two LUT and flip-flop pairs in all 8,150 slices, and together with seeds 228, 234 and 246 added 979,309 positions. Build them with `OPEN_SYNTH_ABC9=0` (ABC9 boxes every placed primitive and exhausts memory) and replay with `--allow-lut-count-over-part-limit`: FASM2BELs emits a LUT6_2 for every LUT site in a touched slice, which exceeds Vivado's 20,800-LUT count for the xc7a35t although the die has the sites. Four LUTs per slice did not route in an hour, and three did not converge either. Run one Vivado replay at a time; parallel replays, routing and ledgers exhausted the 7.8 GB of memory. |
| Clock blocks | Open experiments reproduce verified PLL waveforms, MMCM fine-phase controls, and BUFHCE controls. All 24 PHASER reference-clock profiles matched Vivado's signed frame changes. Separate PHASER input and reference presence profiles reproduced on fixed open routes. Individual hard-block field roles and whole-design PHASER compatibility still need evidence. |
| XADC | Internal-sensor builds assemble end to end. Open routing matched the six native switches per auxiliary pin pair on channels 6, 7, and 15. Isolated pad changes and Rust payload comparisons passed. The channel 15 pair is recorded in the definitions, and the two new native single-pad controls both matched their transferred predictions. |
| Timing | On 88 independent seed-224 hold paths, the clock-skew model reduced median error from 234 ps to 48 ps and missed failures from 24 to one. Empirical margins classified 34 paths correctly and sent 54 for reference checks. Three measured slacks fell outside the intervals. Use Vivado for sign-off in the current scope. |
| Board and publishing | Software comparisons are complete for the cases above. Basys 3 programming, masked readback, and functional checks are pending. No board was detected by `openFPGALoader --scan-usb`. Both repositories are local and committed. GitHub authentication and remotes are pending. |

The ledger closes when each addressable position has an evidenced role or exclusion and the declared feature settings and interactions have independent coverage. Board compatibility is a separate milestone for named workloads.

## Save and reopen

- Harness at `/home/simone/open-xilinx-bitstream`. The harness commit history records the latest checkpoint.
- Definitions and Rust codec at `/home/simone/open-xilinx-bitstream-definitions`, checkpoint `7133a1bb159d57f5d9f4091189ff5417eab5c68e`, which also pins the reproduced ledger.
- Keep the harness `runs/` directory to resume from the existing experiments. It contains the generated bitstreams, checkpoints, comparisons, and staged symlinks. These artifacts are intentionally Git-ignored. If moving machines, carry both repos and the relevant `runs/` tree, and rebuild the staged symlinks for the new paths. The local toolchain is under `~/openxc7`, Vivado is under `~/2026.2/Vivado`, and the harness uses local dependencies under `tools/`.
- Read [AGENTS.md](../AGENTS.md) and the [verification skill](../.agents/skills/xc7-bitstream-verification/SKILL.md) before starting a new experiment. No Vivado process was running at handoff.

## First action when resuming

The latest refresh is `runs/device-coverage-dense.ElSdWMrB`. Its `refresh.sh` lists every controlled record in the ledger. Copy it to a new stage and append new record names for the next refresh. A refresh takes about 20 minutes on this machine.

Unreplayed built candidates in `runs/clb-ranked-candidates227-236.ZPjTUkJs` (seeds 227, 228, 229, 232, 234, 245 to 249) still add new positions; rank them against the latest `device-positions.tsv.gz` with `openxc7/rank-build-coverage.py` before replaying. The best next ledger target is the 229 unexplained PHASER positions. `basys3-clock-probe-unresolved-background.json` groups them by experiment. The PHASER_IN output source sweep showed that one former presence position, word 37 bit 22, is the `OUTPUT_CLK_SRC` default. Single-parameter sweeps of the remaining PHASER_IN, PHASER_OUT and PHASER_REF defaults at both sites should assign more of them.

## Evidence to review

| Experiment | Saved result and next step |
| --- | --- |
| Native CLB replays | [`builds/basys3-clb-ranked-replays-seeds225-252.json`](../builds/basys3-clb-ranked-replays-seeds225-252.json) records the generator settings, switch repairs and artifact hashes of the 13 replays. `openxc7/record-replay-batch.py` rebuilds it from the tracked `.tsv` specification and regenerates every probe byte for byte. `runs/clb-ranked-candidates227-236.ZPjTUkJs/accepted-replay-<seed>.txt` (and `runs/clb-ranked-candidates225-226.T99zWKji` for 225 and 226) identify the accepted evidence directories. Each contains the route counts, complete switch comparison, and per-feature evidence. |
| PHASER input source 1 | `vivado/verify_phaser_input_presence.py --source 1 --source-zero-record` reproduces the result in `basys3-phaser-input-presence-source1-residual.json`. The direct source-0 word prediction failed, as recorded. After Project X-Ray attributed the removed interconnect switches, the 12 residual positions matched source 0 shifted by seven words in both regions. The record has no controlled masks and does not enter the ledger. |
| PHASER output source | `basys3-phaser-output-source.json`. A sealed prediction transferred from PHASER_IN_PHY_X1Y0 matched at PHASER_IN_PHY_X1Y4. PHASE_REF clears word 37 bit 22, MEM_REF also sets bit 25, and FREQ_REF is the default. It is in the ledger. |
| MMCM spread period | `vivado/verify_mmcm_spread_spectrum.py --period-transfer` reproduced all nine frozen upper-region predictions. The definitions record `basys3-mmcm-spread-period.json` scopes the result to a 1 GHz VCO, LOW bandwidth, CENTER_HIGH and DOWN_HIGH, measured periods 4000 to 40000, and held-out periods 4000, 8000, 16000 and 40000 at MMCME2_ADV_X1Y1. |
| XADC channel 15 | `runs/basys3-xadc-aux-channel15-per-pad.CIU1GAbj/verification.json`. Both single-pad removals matched the accepted pad fields and composed to the paired removal. The open assembler now accepts `p` and `n` on channel 15. All four open cases reproduced the expected signed changes, and the Rust payloads matched (`runs/basys3-xadc-auxiliary-open-channel15-single.CBVd5sVo`). The definitions record is `basys3-xadc-auxiliary-channel15-single-pads.json`. |
| First board milestone | When a Basys 3 is connected, start with the [verified seed-3 blinky](../builds/basys3-blinky-seed3.json). Run programming, masked readback, and a functional observation before moving to workloads with more resources. |

In a new session, ask to **continue the Basys 3 bitstream project from `docs/resume-basys3.md`, starting with the staged ledger refresh**.
