# Basys 3 project handoff

Checkpoint from the evening of 14 December 2026. The goal is to build an open implementation flow for the Basys 3 Artix-7 `xc7a35tcpg236-1`, starting with Project X-Ray and checking new evidence against the installed Vivado 2026.2 SW build 6713330. Full Vivado replacement also requires placement, routing, timing analysis, and board validation.

## Where the project stands

| Area | Result |
| --- | --- |
| Reproduced device ledger | **7,549,524 of 17,408,352 data positions have independent evidence (43.37%)**. The denominator excludes 70,304 frame ECC positions. The snapshot records 231 observed set positions without an assigned explanation, 5,595 essential flags without a verified role, and 9,260,213 unobserved data positions. These counts describe different ledger categories. The 14 December refresh added seeds 225 and 226 and the XADC channel 15 pad records, and both inventory passes matched byte for byte. |
| Fabric routing | All 7,272 named and 216 implicit Project X-Ray INT choices have evidence at one or more placements. Seeds 225 and 226 completed native repair and replay after making three physically equivalent switches explicit in each. All 1,592 and 1,848 fixed nets respectively passed with zero unexplained frame differences. Both are in the reproduced ledger. |
| Clock blocks | Open experiments reproduce verified PLL waveforms, MMCM fine-phase controls, and BUFHCE controls. All 24 PHASER reference-clock profiles matched Vivado's signed frame changes. Separate PHASER input and reference presence profiles reproduced on fixed open routes. Individual hard-block field roles and whole-design PHASER compatibility still need evidence. |
| XADC | Internal-sensor builds assemble end to end. Open routing matched the six native switches per auxiliary pin pair on channels 6, 7, and 15. Isolated pad changes and Rust payload comparisons passed. The channel 15 pair is recorded in the definitions, and the two new native single-pad controls both matched their transferred predictions. |
| Timing | On 88 independent seed-224 hold paths, the clock-skew model reduced median error from 234 ps to 48 ps and missed failures from 24 to one. Empirical margins classified 34 paths correctly and sent 54 for reference checks. Three measured slacks fell outside the intervals. Use Vivado for sign-off in the current scope. |
| Board and publishing | Software comparisons are complete for the cases above. Basys 3 programming, masked readback, and functional checks are pending. No board was detected by `openFPGALoader --scan-usb`. Both repositories are local and committed. GitHub authentication and remotes are pending. |

The ledger closes when each addressable position has an evidenced role or exclusion and the declared feature settings and interactions have independent coverage. Board compatibility is a separate milestone for named workloads.

## Save and reopen

- Harness at `/home/simone/open-xilinx-bitstream`. The harness commit history records the latest checkpoint.
- Definitions and Rust codec at `/home/simone/open-xilinx-bitstream-definitions`, checkpoint `08b4d60b4e79c89dbeac7c3645abd6b8794a5597`. The reproduced ledger itself was last pinned at definitions commit `51c6bf5dc331efb27a5ef4d0d2c9efd7f77e27be`.
- Keep the harness `runs/` directory to resume from the existing experiments. It contains the generated bitstreams, checkpoints, comparisons, and staged symlinks. These artifacts are intentionally Git-ignored. If moving machines, carry both repos and the relevant `runs/` tree, and rebuild the staged symlinks for the new paths. The local toolchain is under `~/openxc7`, Vivado is under `~/2026.2/Vivado`, and the harness uses local dependencies under `tools/`.
- Read [AGENTS.md](../AGENTS.md) and the [verification skill](../.agents/skills/xc7-bitstream-verification/SKILL.md) before starting a new experiment. No Vivado process was running at handoff.

## First action when resuming

The staged refresh in `runs/device-coverage-xadc-aux-seed226.s4diGxSu` passed and is pinned in the definitions repository. Two new records are not yet in the ledger: `basys3-xadc-auxiliary-channel15-single-pads.json` and `basys3-mmcm-spread-period.json`. The MMCM record adds 14 positions beyond the existing spread-spectrum record. The single-pad record adds per-pad roles for positions the pair record already covers. Stage a new refresh by copying `refresh.sh` from the previous stage and appending both record names to the `--controlled` list.

## Evidence to review

| Experiment | Saved result and next step |
| --- | --- |
| Native CLB replays | `runs/clb-ranked-candidates225-226.T99zWKji/accepted-replay-225.txt` and `accepted-replay-226.txt` identify the accepted evidence directories. Each contains the route counts, complete switch comparison, and per-feature evidence. |
| PHASER input source 1 | `runs/basys3-phaser-in-presence-second-site.7ZSbYlpU/resume-site-attribution.json`. A direct translation of the complete 38-position source-0 word profile failed because the interconnect changed. After attributing the removed interconnect switches through Project X-Ray, all 12 residual positions matched the translated source-0 positions in both regions. Preserve that scope when recording the result. |
| PHASER output source | `runs/basys3-phaser-input-period-and-source-controls.0ENpVSnX/settings.tsv`. The generated phase-reference and memory-reference images differ from the frequency-reference baseline by one and two data positions respectively. Validate the signed changes on an independent placement before admitting a new field. |
| MMCM spread period | `vivado/verify_mmcm_spread_spectrum.py --period-transfer` reproduced all nine frozen upper-region predictions. The definitions record `basys3-mmcm-spread-period.json` scopes the result to a 1 GHz VCO, LOW bandwidth, CENTER_HIGH and DOWN_HIGH, measured periods 4000 to 40000, and held-out periods 4000, 8000, 16000 and 40000 at MMCME2_ADV_X1Y1. |
| XADC channel 15 | `runs/basys3-xadc-aux-channel15-per-pad.CIU1GAbj/verification.json`. Both single-pad removals matched the accepted pad fields and composed to the paired removal. The open assembler now accepts `p` and `n` on channel 15. All four open cases reproduced the expected signed changes, and the Rust payloads matched (`runs/basys3-xadc-auxiliary-open-channel15-single.CBVd5sVo`). The definitions record is `basys3-xadc-auxiliary-channel15-single-pads.json`. |
| First board milestone | When a Basys 3 is connected, start with the [verified seed-3 blinky](../builds/basys3-blinky-seed3.json). Run programming, masked readback, and a functional observation before moving to workloads with more resources. |

In a new session, ask to **continue the Basys 3 bitstream project from `docs/resume-basys3.md`, starting with the staged ledger refresh**.
