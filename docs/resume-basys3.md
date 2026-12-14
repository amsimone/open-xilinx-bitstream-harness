# Basys 3 project handoff

Checkpoint from 14 December 2026. The goal is to build an open implementation flow for the Basys 3 Artix-7 `xc7a35tcpg236-1`, starting with Project X-Ray and checking new evidence against the installed Vivado 2026.2 SW build 6713330. Full Vivado replacement also requires placement, routing, timing analysis, and board validation.

## Where the project stands

| Area | Result |
| --- | --- |
| Reproduced device ledger | **7,459,052 of 17,408,352 data positions have independent evidence (42.85%)**. The denominator excludes 70,304 frame ECC positions. The snapshot records 231 observed set positions without an assigned explanation, 5,595 essential flags without a verified role, and 9,334,412 unobserved data positions. These counts describe different ledger categories. |
| Fabric routing | All 7,272 named and 216 implicit Project X-Ray INT choices have evidence at one or more placements. Seeds 225 and 226 completed native repair and replay after making three physically equivalent switches explicit in each. All 1,592 and 1,848 fixed nets respectively passed with zero unexplained frame differences. Both are staged for the next ledger run. |
| Clock blocks | Open experiments reproduce verified PLL waveforms, MMCM fine-phase controls, and BUFHCE controls. All 24 PHASER reference-clock profiles matched Vivado's signed frame changes. Separate PHASER input and reference presence profiles reproduced on fixed open routes. Individual hard-block field roles and whole-design PHASER compatibility still need evidence. |
| XADC | Internal-sensor builds assemble end to end. Open routing matched the six native switches per auxiliary pin pair on channels 6, 7, and 15. Isolated pad changes and Rust payload comparisons passed. The channel 15 pair is recorded in the definitions, and the two new native single-pad controls both matched their transferred predictions. |
| Timing | On 88 independent seed-224 hold paths, the clock-skew model reduced median error from 234 ps to 48 ps and missed failures from 24 to one. Empirical margins classified 34 paths correctly and sent 54 for reference checks. Three measured slacks fell outside the intervals. Use Vivado for sign-off in the current scope. |
| Board and publishing | Software comparisons are complete for the cases above. Basys 3 programming, masked readback, and functional checks are pending. No board was detected by `openFPGALoader --scan-usb`. Both repositories are local and committed. GitHub authentication and remotes are pending. |

The ledger closes when each addressable position has an evidenced role or exclusion and the declared feature settings and interactions have independent coverage. Board compatibility is a separate milestone for named workloads.

## Save and reopen

- Harness at `/home/simone/open-xilinx-bitstream`. The source checkpoint immediately before this handoff was `3c6adb8f2b60ea52d282e088a70ab5f75f6a9a6c`.
- Definitions and Rust codec at `/home/simone/open-xilinx-bitstream-definitions`, checkpoint `b3f8a5cb4d32093790f9eeef957dbdec1d1abb4a`. The reproduced ledger itself was last pinned at definitions commit `2466cd2ee7711c70ec543c96bb45f254a8013e10`.
- Keep the harness `runs/` directory to resume from the existing experiments. It contains the generated bitstreams, checkpoints, comparisons, and staged symlinks. These artifacts are intentionally Git-ignored. If moving machines, carry both repos and the relevant `runs/` tree, and rebuild the staged symlinks for the new paths. The local toolchain is under `~/openxc7`, Vivado is under `~/2026.2/Vivado`, and the harness uses local dependencies under `tools/`.
- Read [AGENTS.md](../AGENTS.md) and the [verification skill](../.agents/skills/xc7-bitstream-verification/SKILL.md) before starting a new experiment. No Vivado process was running at handoff.

## First action when resuming

Recompute and independently reproduce the ledger with the already accepted seeds 225 and 226 and the verified XADC pad records. The artifact links are staged on this machine. This command starts the refresh. Run it once in the staged directory and inspect `refresh.log` if it stops partway.

```bash
cd /home/simone/open-xilinx-bitstream
stage=runs/device-coverage-xadc-aux-seed226.s4diGxSu
bash "$stage/refresh.sh" "$stage" \
  202 203 204 206 207 208 209 210 211 212 213 214 215 217 218 219 220 221 222 224 225 226 \
  > "$stage/refresh.log" 2>&1
```

The refresh runs the inventory twice and compares the summary, tile tables, and decompressed position ledgers. On success, pin `reproduced/device-coverage.json` and `clock-observations.json` in the definitions repo and update the harness README with the reproduced counts and definitions commit. Keep the 42.85% figure as the published local baseline until the refresh passes.

## Evidence to review after the refresh

| Experiment | Saved result and next step |
| --- | --- |
| Native CLB replays | `runs/clb-ranked-candidates225-226.T99zWKji/accepted-replay-225.txt` and `accepted-replay-226.txt` identify the accepted evidence directories. Each contains the route counts, complete switch comparison, and per-feature evidence. |
| PHASER input source 1 | `runs/basys3-phaser-in-presence-second-site.7ZSbYlpU/resume-site-attribution.json`. A direct translation of the complete 38-position source-0 word profile failed because the interconnect changed. After attributing the removed interconnect switches through Project X-Ray, all 12 residual positions matched the translated source-0 positions in both regions. Preserve that scope when recording the result. |
| PHASER output source | `runs/basys3-phaser-input-period-and-source-controls.0ENpVSnX/settings.tsv`. The generated phase-reference and memory-reference images differ from the frequency-reference baseline by one and two data positions respectively. Validate the signed changes on an independent placement before admitting a new field. |
| MMCM spread period | `runs/basys3-mmcm-spread-period-upper-transfer.vnEB1tpC/resume-verification.json`. All nine frozen upper-region frame predictions, including the baseline, matched. Package the precise tested VCO, mode, and period scope into a definitions record before using it to extend the ledger. |
| XADC channel 15 | `runs/basys3-xadc-aux-channel15-per-pad.CIU1GAbj/resume-verification.json`. Both independent six-position single-pad predictions matched. The committed channel 15 record and open assembler currently cover the paired test. Add the individual pad evidence before extending the assembler's accepted channel 15 cases. |
| First board milestone | When a Basys 3 is connected, start with the [verified seed-3 blinky](../builds/basys3-blinky-seed3.json). Run programming, masked readback, and a functional observation before moving to workloads with more resources. |

In a new session, ask to **continue the Basys 3 bitstream project from `docs/resume-basys3.md`, starting with the staged ledger refresh**.
