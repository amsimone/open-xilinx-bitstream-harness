# Additional FPGA board targets

Planning inventory checked on 15 December 2026 and extended on 18 December 2026. Each row gives the upstream starting point and the local directory reserved for future runs. New targets are at source-review stage. The [Basys 3 verification workflow](../.agents/skills/xc7-bitstream-verification/SKILL.md) defines the evidence needed to accept a transfer.

## 7-series

| Board | FPGA part and device IDCODE | Local nextpnr chip database | Board references | Run directory |
| --- | --- | --- | --- | --- |
| PYNQ-Z2 | Zynq-7020 `xc7z020clg400-1`, `0x03727093` | Present | [TUL board files](https://github.com/Xilinx/XilinxBoardStore/tree/2022.2/boards/TUL/pynq-z2/A.0), [PYNQ base overlay](https://pynq.readthedocs.io/en/v3.1/pynq_overlays/pynqz2/pynqz2_base_overlay.html) | `runs/targets/pynq-z2/` |
| ADALM-PLUTO | Zynq-7010 `xc7z010clg225-1`, `0x03722093` | Built locally | [Analog Devices HDL project](https://analogdevicesinc.github.io/hdl/projects/pluto/index.html), [exact project part](https://github.com/analogdevicesinc/hdl/blob/8af12044e2c385f57209fae243e5514804b29a5e/projects/pluto/system_project.tcl), [firmware](https://github.com/analogdevicesinc/plutosdr-fw) | `runs/targets/adalm-pluto/` |
| Red Pitaya v1 standard | Original STEMlab, working part Zynq-7010 `xc7z010clg400-1`, `0x03722093` | Built locally | [Original board schematics](https://downloads.redpitaya.com/doc/Schematics/Schematics_STEM_125-14_v1.1_LN.pdf), [vendor FPGA source and constraints](https://github.com/RedPitaya/RedPitaya-FPGA), [model selection](https://redpitaya.readthedocs.io/en/latest/developerGuide/fpga/projects/top.html) | `runs/targets/red-pitaya-v1/` |
| NiteFury | Artix-7 `xc7a200tfbg484-2`, `0x03636093` | Present | [RHS hardware and sample projects](https://github.com/RHSResearchLLC/NiteFury-and-LiteFury), [original and II example targets](https://github.com/sifferman/vivado_acorn) | `runs/targets/nitefury/` |
| LiteFury | Artix-7 `xc7a100tfgg484-2L`, `0x03631093` | Built locally | [RHS hardware and sample projects](https://github.com/RHSResearchLLC/NiteFury-and-LiteFury) | `runs/targets/litefury/` |
| Arty A7-35T | Artix-7 `xc7a35ticsg324-1L`; open flow uses `xc7a35tcsg324-1` (same die, package and pinout), `0x0362d093` | Built locally | [Digilent master XDC](https://github.com/Digilent/digilent-xdc/blob/master/Arty-A7-35-Master.xdc) | `runs/targets/arty-a7-35t/` |
| EBAZ4205 (former miner control board) | Zynq-7010 `xc7z010clg400-1`, `0x03722093` (same part as Red Pitaya) | Built locally | [Community board notes and XDC](https://github.com/xjtuecho/EBAZ4205) | `runs/targets/ebaz4205/` |
| Arty S7-50 | Spartan-7 `xc7s50csga324-1`, `0x0362f093` | Built locally | [Digilent master XDC](https://github.com/Digilent/digilent-xdc/blob/master/Arty-S7-50-Master.xdc) | `runs/targets/arty-s7-50/` |
| Cmod S7-25 | Spartan-7 `xc7s25csga225-1`, `0x037c4093`; frame layout from the `csga324` package via `openxc7/part-overrides/` | Built locally | [Digilent master XDC](https://github.com/Digilent/digilent-xdc/blob/master/Cmod-S7-25-Master.xdc) | `runs/targets/cmod-s7-25/` |
| Seeed Spartan Edge Accelerator | Spartan-7 `xc7s15ftgb196-1`, `0x03620093` | Not possible: no Project X-Ray fabric for the XC7S15 die | [Seeed wiki](https://wiki.seeedstudio.com/Spartan-Edge-Accelerator-Board/) | `runs/targets/seeed-spartan-edge/` |
| Cora Z7-07S | Zynq-7007S `xc7z007sclg400-1` | No Project X-Ray part directory | [Digilent master XDC](https://github.com/Digilent/digilent-xdc/blob/master/Cora-Z7-07S-Master.xdc) | `runs/targets/cora-z7-07s/` |
| Arty A7-100T | Artix-7 `xc7a100tcsg324-1`, `0x03631093` | Built locally | [Digilent master XDC](https://github.com/Digilent/digilent-xdc/blob/master/Arty-A7-100-Master.xdc) | `runs/targets/arty-a7-100t/` |
| ZedBoard | Zynq-7020 `xc7z020clg484-1`, `0x03727093` | Built locally | [Digilent master XDC](https://github.com/Digilent/digilent-xdc/blob/master/Zedboard-Master.xdc) | `runs/targets/zedboard/` |
| Alchitry Au | Artix-7 `xc7a35tftg256-1`, `0x0362d093` | Built locally | [Alchitry Labs pin table](https://github.com/alchitry/Alchitry-Labs-V2/blob/master/src/main/kotlin/com/alchitry/labs2/hardware/pinout/AuPin.kt), [schematic](https://cdn.alchitry.com/docs/alchitry_au_sch.pdf) | `runs/targets/alchitry-au/` |
| Genesys 2 | Kintex-7 `xc7k325tffg900-2`, `0x03651093` | Not built yet | [Digilent master XDC](https://github.com/Digilent/digilent-xdc/blob/master/Genesys-2-Master.xdc) | `runs/targets/genesys2/` |

Intermediate die references without a chosen board: Spartan-7 `xc7s100fgga676-1`, Zynq `xc7z015clg485-1`, `xc7z030sbg485-1` and `xc7z045ffg900-2` (ZC706), and Kintex-7 `xc7k70tfbg484-1` and `xc7k160tffg676-2`. Each has a seed bitstream under `runs/targets/<name>/seed-fixture/`.

The installed Project X-Ray database contains the four exact part directories, each with part metadata, frame layout and package pins. It also contains the three die tile grids and the Artix-7 and Zynq-7000 family mapping tables. The nextpnr column reflects files already on this machine under `~/openxc7/share/nextpnr/xilinx-chipdb`. The OpenXC7 distribution lists the `xc7z010` and `xc7z020` CLG package families and `xc7a200t` FBG484. Check the exact-part inventory of the release chosen when obtaining the two missing local chip databases. [Installed database revision](https://github.com/openXC7/prjxray-db/tree/a90f27c1caefee5276f47440f4c730b50519a86f) · [OpenXC7 supported devices](https://github.com/openXC7/distribution#supported-devices) · [Project X-Ray database format](https://f4pga.readthedocs.io/projects/prjxray/en/latest/dev_database/description.html)

Our existing portability screen already includes the exact PYNQ-Z2 and NiteFury parts. On each part, all 11,822 compared tile-relative CLB, INT, DSP and BRAM assignments agree with the pinned Basys 3 database. Their device frame ranges differ. These comparisons identify transfer candidates for the first held-out runs. [Recorded portability screen](../builds/basys3-7series-transfer-screen.json)

The screen has been followed by complete checks. Held-out designs on the exact Basys 3, PYNQ-Z2 and NiteFury parts have no unexplained position, and the definitions repository holds a block field, fabric check and configuration register record for each. A Basys 3 has loaded bitstreams made without Vivado, see [hardware](../hardware/README.md). No other board has.

Pluto and Red Pitaya share the XC7Z010 die. Reuse tile-relative fabric predictions across them, with separate package pins, external clocks, board fixtures and processing-system configuration. Confirm the exact Red Pitaya PCB revision when selecting its constraints. The initial Zynq scope is programmable logic (PL) with the board's existing processing-system (PS) setup. The AD936x and converter interfaces are later, board-specific workloads. [OpenXC7 Zynq scope](https://github.com/openXC7/distribution) · [Pluto HDL](https://analogdevicesinc.github.io/hdl/projects/pluto/index.html) · [Red Pitaya project guide](https://redpitaya.readthedocs.io/en/latest/developerGuide/fpga/projects/top.html)

## UltraScale+

| Board | FPGA part | Open bitstream starting point | Board references | Run directory |
| --- | --- | --- | --- | --- |
| BCU1525 | Virtex UltraScale+ `xcvu9p-fsgd2104-2L-e` | Byteman lists VU9P. The checked Bitfiltrator tree has no exact `xcvu9p` device summary. Plan for multiple SLRs. | [BCU1525 project notes](https://github.com/FeSens/openTPU/blob/main/docs/bcu1525.md), [related VCU1525 board files](https://github.com/Xilinx/XilinxBoardStore/tree/2022.2/boards/Xilinx/vcu1525/1.3) | `runs/targets/bcu1525/` |
| Kria 260 | Zynq UltraScale+ K26. Working starter-kit part `xck26-sfvc784-2lv-c`. | Bitfiltrator has an `xck26` summary. | [K26 data sheet](https://docs.amd.com/r/en-US/ds987-k26-som/Functional-Overview-and-Block-Diagram), [KV260](https://docs.amd.com/r/en-US/ug1089-kv260-starter-kit), [KR260](https://docs.amd.com/r/en-US/ug1092-kr260-starter-kit) | `runs/targets/kria-260/` |
| ZCU104 | Zynq UltraScale+ `xczu7ev-ffvc1156-2-e` | [Coverage and timing ledger](../builds/zcu104-upstream-coverage.json) with a Bitfiltrator baseline and a candidate LUT position. Project U-Ray has ZCU104 test designs. The definitions repository has a record of the format, CLB, routing and block checks (`devices/xczu7ev-ffvc1156-2-e/zcu104-baseline.json`), made with Vivado only. | [AMD part](https://docs.amd.com/r/2023.1-English/ug1393-vitis-application-acceleration/Platforminfo-for-xilinx_zcu104_base_202010_1), [AMD board files](https://github.com/Xilinx/XilinxBoardStore/tree/2022.2/boards/Xilinx/zcu104/1.1), [PYNQ overlay](https://github.com/Xilinx/PYNQ/tree/master/boards/ZCU104/base) | `runs/targets/zcu104/` |
| Alibaba Cloud AS02MC04, working identification | Kintex UltraScale+ `xcku3p-ffvb676-1-e` | Bitfiltrator has an `xcku3p` summary. | [Card identification and notes](https://github.com/dkozel/Alibaba-Cloud-FPGA), [LiteX board definition and pins](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/alibaba_xcku3p.py) | `runs/targets/alibaba-as02mc04/` |
| Ultra96 and Ultra96-V2 | Zynq UltraScale+ `xczu3eg-sbva484-1-e` and `-1-i` | Project U-Ray has XCZU3EG device grids. | [Avnet board files](https://github.com/Avnet/bdf/tree/master/ultra96v2/1.3) | `runs/targets/ultra96/`, `runs/targets/ultra96-v2/` |
| ZUBoard 1CG | Zynq UltraScale+ `xczu1cg-sbva484-1-e` | Smallest Zynq UltraScale+; Vivado builds it locally. | | `runs/targets/zuboard-1cg/` |
| Spartan UltraScale+ evaluation board, to be chosen (e.g. AMD SCU35 kit) | Spartan UltraScale+, working part `xcsu35p`; package to be confirmed from the chosen board | Newest low-cost family. No open database known. Expected to reuse the UltraScale+ fabric rows of the ZCU104 work. Vivado device support is not installed on the Basys 3 machine; confirm the first Vivado release that supports the part and whether the free edition covers it. | | `runs/targets/spartan-uplus/` |
| AUBoard-15P, working choice | Artix UltraScale+ `xcau15p`; package to be confirmed from the board | Low-cost UltraScale+ fabric with GTH transceivers. No open database known. Same reuse and Vivado checks as Spartan UltraScale+. | | `runs/targets/auboard-15p/` |

KV260 and KR260 use the K26. The carrier determines board pin assignments and supported peripherals. Record the carrier model before choosing a board fixture. Confirm `AS02MC04` on the Alibaba card before adopting its XDC or LiteX pin assignments. BCU1525 pin assignments also require a check against the actual card revision before reusing its VCU1525 reference. [AMD Kria hardware](https://github.com/Xilinx/KRS/blob/main/sphinx/source/docs/hardware.md) · [AS02MC04 hardware notes](https://essenceia.github.io/projects/alibaba_cloud_fpga/) · [BCU1525 project notes](https://github.com/FeSens/openTPU/blob/main/docs/bcu1525.md)

### What the open projects cover

- **Project U-Ray** provides experimental fuzzers and partial tile-level mappings for UltraScale+ resources. Its checked database revision contains device grids and part files for two XCZU3EG packages. Use those mappings as candidates where tile types agree. Its ZCU104 test designs supply reference fixtures. [Project U-Ray](https://github.com/f4pga/prjuray) · [Database revision](https://github.com/f4pga/prjuray-db/tree/affbc5e555ebae16475f32e8fb2d6565d4204f3f) · [ZCU104 test source](https://github.com/f4pga/prjuray/blob/c550b03a26b4c4a9c4453353bd642a21f710b3ec/minitests/litex/linux/zcu104/README.md)
- **Bitfiltrator** is an EPFL tool that extracts frame layout and selected resource locations from UltraScale and UltraScale+ bitstreams. For example, given a physical LUT site it can report the frame and bit positions of the LUT truth table. It also covers selected flip-flop and block RAM fields. Its published files give us reference geometry for K26, ZU7EV and KU3P. Routing coverage and whole-design assembly still need separate work. [Tool and examples](https://github.com/epfl-vlsc/bitfiltrator) · [K26 summary](https://github.com/epfl-vlsc/bitfiltrator/blob/79b9bd66ecae31354936143180fa578dc5732baf/resources/devices/xck26.json) · [ZU7EV summary](https://github.com/epfl-vlsc/bitfiltrator/blob/79b9bd66ecae31354936143180fa578dc5732baf/resources/devices/xczu7ev.json) · [KU3P summary](https://github.com/epfl-vlsc/bitfiltrator/blob/79b9bd66ecae31354936143180fa578dc5732baf/resources/devices/xcku3p.json)
- **RapidWright** provides device topology and checkpoint data. **Byteman** provides an independent frame and relocation reference and lists XCVU9P explicitly. The documented experimental **nextpnr-xilinx** UltraScale+ flow still uses Vivado for bitstream generation. LiteX and vendor board designs provide fixtures and constraints. [RapidWright](https://www.rapidwright.io/docs/Introduction.html) · [Byteman](https://github.com/FPGA-Research/byteman) · [nextpnr-xilinx](https://github.com/gatecat/nextpnr-xilinx)

## UltraScale (20 nm)

| Board | FPGA part | Open bitstream starting point | Board references | Run directory |
| --- | --- | --- | --- | --- |
| KCU105 | Kintex UltraScale `xcku040-ffva1156-2-e` | Bitfiltrator handles UltraScale frame layouts. No open tile database known. The fabric is close to UltraScale+ but not identical, so rows must be checked rather than carried over. Used boards and surplus cards with this family are cheap. Vivado device support is not installed on the Basys 3 machine; confirm the licence edition. | | `runs/targets/kcu105/` |

Added on 26 December 2026. None of these three has a seed bitstream or a round yet.

## First verification passes

1. Start with a small PYNQ-Z2 PL fixture and a small NiteFury fabric fixture, using the local chip databases. Audit the part and family selectors in the current Basys 3 build, ledger and frame tooling. Start with LUT INIT, a register and a short fixed route using verified package pins. Seal complete signed frame predictions for an independent target placement. Record the part, package, speed grade, IDCODE, geometry, physical PIPs and input hashes with the accepted evidence. Then extend the Zynq checks to Pluto and Red Pitaya.
2. Start UltraScale+ format work on ZCU104, where both the device summary and vendor references are available. Check frame addressing and order, frame boundaries, ECC and configuration CRC using [AMD UG570](https://docs.amd.com/r/en-US/ug570-ultrascale-configuration) and independent reference images before adding a feature ledger. Test LUT and BRAM mappings at held-out placements, then transfer to K26 and KU3P. Give VU9P a separate multi-SLR check for address sequencing and cross-SLR routes.
3. Keep per-part counts for upstream candidates, independently verified positions, unexplained changes and unobserved positions. Record software reconstruction and board tests separately. Run timing comparisons on the same routed paths and keep part and speed grade in the timing evidence.


## First round results

Run on 18 and 19 December 2026 with Vivado 2026.2 build 6713330. Nothing here has been programmed onto a board. [Seed bitstreams](../builds/target-seed-bitstreams.json) are board-independent: STARTUP CFGMCLK drives a global buffer and an 8-bit counter, with no package pins.

**Seed bitstreams.** Vivado built 27 of 30 target parts, and each wrote its expected IDCODE where one is known. The KU3P and KU5P stop with "Loading part failed" because the local Kintex UltraScale+ device data is incomplete. The VU9P is not installed. The two XC7Z010 packages (Pluto and Red Pitaya) and the XC7Z007S (Cora Z7-07S) give the same payload length. The XC7Z010 packages give byte-identical payloads, because the fabric format belongs to the die, not the package.

**7-series counter.** Each board below ran the generic counter (`openxc7/blinky.v`) through Yosys, nextpnr-xilinx and Project X-Ray, with pins from `boards/<board>.json`. The project encoder reproduced the OpenXC7 payload byte for byte on every board. A Vivado replay then used the same placement and routing, with the clock-rebuffer and PLL-load controls. `openxc7/board-round.sh <board> <xc7-bitstream>` runs the whole round, and `openxc7/summarize-board-round.py <board>` writes the record.

| Board | Part | Unexplained open-only / Vivado-only positions | Record |
| --- | --- | --- | --- |
| PYNQ-Z2 | `xc7z020clg400-1` | 0 / 0 | [record](../builds/pynq-z2-blinky-seed1.json) |
| Red Pitaya v1 | `xc7z010clg400-1` | 0 / 0 | [record](../builds/red-pitaya-v1-blinky-seed1.json) |
| EBAZ4205 | `xc7z010clg400-1` | 0 / 0 | [record](../builds/ebaz4205-blinky-seed1.json) |
| ADALM-PLUTO | `xc7z010clg225-1` | 0 / 7, named by lookup: STEPDOWN on unbonded bank-34 pads and `CFG_CENTER_MID` `ALWAYS_ON_PROP1`-`3` | [record](../builds/adalm-pluto-blinky-seed1.json) |
| Arty A7-35T | `xc7a35tcsg324-1` | 0 / 0 | [record](../builds/arty-a7-35t-blinky-seed1.json) |
| LiteFury | `xc7a100tfgg484-2L` | 0 / 0 | [record](../builds/litefury-blinky-seed1.json) |
| Arty S7-50 | `xc7s50csga324-1` | 0 / 0 | [record](../builds/arty-s7-50-blinky-seed1.json) |
| NiteFury | `xc7a200tfbg484-2` | Replay deferred: fasm2bels needs about 7.5 GB for the XC7A200T | [record](../builds/nitefury-blinky-seed1.json) |
| Cmod S7-25 | `xc7s25csga225-1` | 0 / 0, with the frame-layout override below | [record](../builds/cmod-s7-25-blinky-seed1.json) |
| Arty A7-100T | `xc7a100tcsg324-1` | 0 / 0 | [record](../builds/arty-a7-100t-blinky-seed1.json) |
| Alchitry Au | `xc7a35tftg256-1` | 0 / 0 | [record](../builds/alchitry-au-blinky-seed1.json) |
| ZedBoard | `xc7z020clg484-1` | 0 / 3, named by lookup: `CFG_CENTER_MID` `ALWAYS_ON_PROP1`-`3`, as on the Pluto | [record](../builds/zedboard-blinky-seed1.json) |

**Cmod S7-25 frame layout.** The pinned `part.yaml` for `xc7s25csga225-1` is a stub without the frame layout. The layout belongs to the die, so `openxc7/part-overrides/` supplies the one from the same die's `csga324` package, and `openxc7/xc7target.py` serves it through an overlay of the pinned database. Vivado's own `csga225` seed bitstream agrees: same IDCODE, and 3,068 frames, the layout's 3,060 plus 2 pad frames per frame row. The counter round closes with it. [override and provenance](../openxc7/part-overrides/README.md)

**`ALWAYS_ON_PROP`.** Vivado sets `CFG_CENTER_MID` `ALWAYS_ON_PROP1`-`3` on the Pluto (`clg225`) and ZedBoard (`clg484`) builds but not on any `clg400` build of the same dies (PYNQ-Z2, Red Pitaya, EBAZ4205). The three positions are those of `ICAP.IN_USE`, the presence of `ICAP_X0Y1`. Why Vivado sets them in these builds is open.

Two controls generalized during the round:
- **PLL-load control:** the open flow can use a regional clock row in any clock region. `vivado/clock_cmt_probe.tcl` accepts an `HCLK_CMT` tile as its target, and `vivado/compare_fasm_replay.py` credits a `BUFHCLK<n>_USED` difference when that tile's PLL load sets the same bits.
- **PUDC_B control:** in a 1.2-1.8 V bank, Vivado writes the low-voltage input buffer and keeps STEPDOWN on the PUDC_B pin, so `openxc7/pudc-b-fasm.py` reads the design's FASM to choose.

**UltraScale+ LUT INIT.** `vivado/us_lut_probe.tcl` and `vivado/us_lut_positions.py` locate all 64 INIT bits of one LUT6 from differential Vivado bitstreams. A register toggle calibrates the offsets against Vivado's logic location file. Frames have 93 words, and words 45 and 46 carry the recomputed frame ECC.

| Board | Part | Result |
| --- | --- | --- |
| ZCU104 | `xczu7ev-ffvc1156-2-e` | All 64 positions at SLICE_X48Y0 located. INIT[0] at frame `0x0000570b`, word 0, bit 15 matches the Bitfiltrator candidate. [record](../builds/zcu104-lut-init-x48y0.json) |
| Ultra96 | `xczu3eg-sbva484-1-e` | Sealed transfer from the ZCU104: 64 of 64. [record](../builds/ultra96-lut-init-transfer.json) |
| Kria K26 | `xck26-sfvc784-2LV-c` | The first sealed prediction failed, 0 of 64, because its rule took an offset from two different anchor registers. With a corrected column-relative rule, a new held-out site matched 64 of 64. [failed](../builds/kria-260-lut-init-transfer-v1.json), [record](../builds/kria-260-lut-init-transfer.json) |

The accepted mappings are under `devices/<part>/` in the definitions repository.

Keep reusable fixtures and validators in this harness. Keep compact build evidence in `builds/` and accepted mappings under `devices/<exact-part>/` in the [definitions repository](https://github.com/amsimone/open-xilinx-bitstream-definitions). Store future reference images, generated scripts and run output under the ignored directories listed above. Add device records when the first evidence is accepted.
