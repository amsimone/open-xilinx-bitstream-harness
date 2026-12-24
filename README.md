# Open Xilinx bitstream harness

This repository contains the experiments and verification tools for an open Xilinx 7-series bitstream flow. The first target is the Digilent Basys 3 and its Artix-7 `xc7a35tcpg236-1`. The reference tool is Vivado **2026.2, SW build 6713330**. Project X-Ray provides the starting database.

The reproduced Basys 3 ledger has independent evidence for **11,896,039 of 17,408,352 frame data positions (68.34%)**. This software milestone includes fixed-route replays, controlled bitstream comparisons, and timing benchmarks. Tests on a Basys 3 board are described in [`hardware/`](hardware/README.md). [Status and restart guide](docs/resume-basys3.md) · [Reproduced coverage record](https://github.com/amsimone/open-xilinx-bitstream-definitions/blob/7133a1bb159d57f5d9f4091189ff5417eab5c68e/devices/xc7a35tcpg236-1/basys3-device-coverage.json)

## Repository layout

- [`vivado/`](vivado) contains native experiment drivers, fixture sources, and verifiers.
- [`hardware/`](hardware/README.md) contains the tests on a connected board.
- [`ultrascale_plus/`](ultrascale_plus/README.md) contains the checks for UltraScale+ parts, starting with the ZCU104.
- [`openxc7/`](openxc7) contains open-flow build scripts, database overlays, and coverage tools.
- [`builds/`](builds) contains compact evidence records and artifact hashes.
- [`docs/`](docs) contains the experiment guide, project design notes, and restart guide.

The [companion definitions repository](https://github.com/amsimone/open-xilinx-bitstream-definitions) holds the accepted device data and Rust bitstream library. Keep that checkout next to this one. Generated bitstreams, checkpoints, reports, tool downloads, and one-off scripts stay in ignored local directories.

## Get started

1. Check the [pinned tools](docs/experiments.md#local-tools).
2. Run the [first clocked build and feature ledger](docs/experiments.md#build-ledger).
3. Use the [verification workflow](.agents/skills/xc7-bitstream-verification/SKILL.md) to scope experiments and record independent comparisons.

[Experiment guide](docs/experiments.md) · [Additional board targets](docs/board-targets.md) · [Project design notes](docs/open-xilinx-bitstream-toolchain-design-notes.md)
