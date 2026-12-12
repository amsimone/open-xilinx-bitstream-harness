# Open Xilinx bitstream toolchain — design notes

13 Nov 2026 · Simone Amoroso

## Goal and scope

Build, mostly with AI agents, an open device database and bitstream toolchain for AMD/Xilinx FPGAs that reproduces Vivado bitstreams bit-exactly. Start on 7-series, then move to UltraScale+, and beat existing open tools on coverage, speed and timing.

The project produces four things:

- **Bitstream library:** packets, frames, CRC/ECC, partial and compressed bitstreams, readback.
- **Device database:** tile grid, routing graph, bit mapping for every feature, and timing, with provenance on every entry.
- **Decompiler and assembler:** bitstream ↔ placed-and-routed netlist, bit-exact both ways.
- **Fuzzing harness:** the machinery that builds and maintains the database, reusable on any new family.

Place and route uses nextpnr-xilinx at first. An in-house P&R is a later decision, once the database is trusted.

Out of scope: bitstream encryption, keys, eFUSE and secure boot; disassembling or patching Vivado binaries; Versal.

## Where AI fits

AI proposes, Vivado and the solver decide. Agents do the open-ended work that cost Project X-Ray most of its human hours: understanding features, writing generators, chasing anomalies. Exact solvers do the bit correlation. No database entry exists without experiments that support it.

| Task | Done by | Notes |
| --- | --- | --- |
| Enumerate the feature space | Agent | Reads Vivado property dumps (`list_property`, `report_property` on sites, BELs, cells, with legal values) and the user guides (UG474 CLB, UG471 SelectIO, UG472 clocking, UG473 BRAM, UG479 DSP, GT guides). Output: a feature catalogue per tile type. |
| Write experiment generators | Agent | Tcl or RapidWright generators per primitive family. This was the bulk of manual work in Project X-Ray. |
| Choose what to probe next | Agent + scheduler | Agent ranks feature families by value and uncertainty; scheduler enforces the Vivado-hours budget. |
| Design the experiment batch | Classical | Group testing and adaptive designs, packing many sparse features per compile. |
| Solve bit mappings | Classical | GF(2) elimination, set intersection, SAT/SMT for multi-bit encodings. Deterministic and auditable. |
| Propose encodings and structure | Agent, then solver | Hypotheses such as one-hot, binary, inverted, mux row × column, LUT INIT permutation. Each is confirmed by targeted experiments. |
| Resolve anomalies | Agent | Contradictions, unexplained bits, bits outside the expected tile, Vivado auto-inserted features. Agent investigates and designs disambiguating runs. |
| Transfer to new tiles and families | Agent, then solver | Proposes a mapping from an analogous solved tile; a few experiments confirm or reject it. |
| Work around Vivado DRCs | Agent | Learns which configurations Vivado rejects and which DRC waivers are safe. |
| Fit the timing model | Classical | Regression on Vivado STA data across corners; agent sets up the sweeps. |
| Write the toolchain code | Agent | Rust; the round-trip suite is the acceptance test. |
| Write the documentation | Agent | Human-readable pages per tile type, generated from the database. |

The benchmark: run the pipeline blind on Artix-7 and score it against prjxray-db for recall, precision and Vivado-hours spent. It is also the clearest demo of agents doing serious hardware work.

## Design decisions

The core rule: agents never write to the database directly. Everything else follows from treating Vivado as the only oracle and every mapping as a claim that needs evidence.

| Area | Decision | Why |
| --- | --- | --- |
| Language | Rust core. Tcl only as glue inside Vivado. Python bindings later. | One fast binary, strong types for the database, no runtime to ship. |
| Oracle | Vivado at pinned versions, headless. RapidWright for device-model extraction. | Version stored with every result; new releases are re-checked, not assumed identical. |
| Clean room | Analyse only Vivado outputs: bitstreams, reports, Tcl queries, checkpoints. No disassembly. | Defensible position, written down for legal review. |
| Device model | Dumped once from Vivado Tcl or RapidWright into the in-house schema. | The one part that cannot sensibly be built from scratch. |
| Feature model | Typed attributes: tile type, site, attribute, enumerated or integer value. FASM import and export for interop. | FASM strings lose type information and make multi-bit encodings awkward. |
| Bit mapping | Per tile type, tile-relative (frame offset, word, bit). A feature value is a boolean formula over bits. Instances resolved through grid base addresses. | One solved tile type covers every instance, part and family that shares it. |
| Storage | Content-addressed and versioned. Binary columnar for the tools (mmap); canonical text export for review and diffs. | Fast loading without multi-minute chipdb builds; readable history. |
| Provenance | Each mapping records experiment IDs, confirmation count, Vivado version, solver, and any agent hypothesis involved. | Every bit is traceable and re-checkable. |
| Confidence levels | Hypothesised → solved → round-trip verified → hardware verified. | Tools can refuse to use anything below a chosen level. |
| Experiment spec | Declarative and hashed. Designs built already placed and routed (fixed LOC, BEL, routes), skipping synthesis. | Same hash means a cached result, never a recompile. |
| Fuzzing bitstream settings | CRC off, no compression; logic location file and essential bits always written. | Clean diffs, plus free ground truth for state bits. |
| Solver | Exact methods only. Must return counterexamples when it fails. | Failures become inputs for the anomaly agent instead of silent gaps. |
| Validation | Four tiers: bit-exact round trip on Vivado designs; held-out random designs; hardware configure + readback + functional test; agreement with prjxray-db on 7-series. | Each tier catches errors the previous one misses. |
| Bitstream layer | Its own crate with no database dependency. | Useful on its own, and testable against UG470/UG570 alone. |
| Interop | Emit FASM and prjxray-db-compatible output from day one. | nextpnr-xilinx and openXC7 can use the results while in-house tools mature. |

## The harness

The harness is a closed loop: agents emit experiment specs, a Vivado pool compiles them, the solver turns bitstream diffs into mappings, and every failure flows back to the agents.

```mermaid
flowchart TB
    subgraph AG["AI agents"]
        A1["Anomaly agent<br/>explains failures, designs disambiguating runs"]
        A2["Feature agent<br/>reads docs + property dumps,<br/>writes the feature catalogue"]
        A3["Generator agent<br/>writes Tcl / RapidWright<br/>experiment generators"]
    end
    AG -- experiment specs --> Q["Experiment queue<br/>hashed specs, scheduler,<br/>Vivado-hours budget, cache"]
    Q --> W["Vivado worker pool<br/>pinned version, headless,<br/>persistent Tcl sessions, pre-routed designs"]
    W --> S["Artifact store<br/>content-addressed: bitstreams, .ll files,<br/>essential bits, reports"]
    S -- bitstream diffs --> SOL["Solver<br/>GF(2), set intersection,<br/>SAT/SMT for encodings"]
    SOL --> DB[("Device database<br/>typed features, bit formulas,<br/>provenance + confidence,<br/>exports FASM, prjxray-db")]
    DB --> V["Validation<br/>round-trip CI against Vivado,<br/>hardware farm: configure, readback, functional tests"]
    SOL -. counterexamples .-> A1
    V -. failures .-> A1
```

Agents can submit specs and read results, nothing more. The solver is the only writer to the database.

- **Vivado workers:** one persistent Tcl session per worker, many experiments per session to amortise startup. Designs are built in memory with fixed LOC, BEL and routes; DRCs are waived only from an allow-list. Size the pool by RAM, not cores.
- **Cache:** key = hash of spec, Vivado version and part. Re-running a known spec costs nothing.
- **Hardware farm:** boards on a USB hub with per-port power switching. Configure over JTAG with openFPGALoader; an in-house readback tool (protocol in UG470) compares configuration memory, masking dynamic bits.
- **Metrics:** coverage per tile type, mappings per confidence level, Vivado-hours spent, precision and recall against prjxray-db.

## Timing model

Timing is collected alongside the bits, from phase 2 onward, not as a late phase. Vivado's timing engine is the oracle for every number. Silicon measurements check the model's shape and guard band but never replace Vivado's numbers for sign-off.

### What to collect

| Data | Granularity | How it is collected |
| --- | --- | --- |
| Interconnect delays | Per wire and PIP of each tile type: intrinsic delay, resistance, capacitance, driver strength | Speed-model queries in Vivado Tcl, then fixed-route path sweeps decomposed by regression |
| Load dependence | The same elements under varying fanout and downstream wire load | Load sweeps: one driver routed into 1 to N sinks along chosen wires |
| Cell arcs | Per primitive, per pin, per configuration: LUT inputs A1–A6, clock-to-out, setup and hold, carry chain, BRAM and DSP per register and pipeline setting, LUTRAM, SRL | Timing-arc property queries (`get_timing_arcs`), confirmed with minimal designs and `report_timing` |
| Clock network | Insertion delay and skew per buffer type (BUFG, BUFH, BUFR, BUFIO) and clock region; clock pessimism (CPPR) | One clock driven into registers in every region; clock-path detail from `report_timing` and `report_clock_networks` |
| MMCM and PLL | Compensation delay, jitter and phase error as functions of M, D, O and phase settings | Configuration sweeps; derived clocks and uncertainty read from `report_clocks` and timing reports |
| I/O | Buffer delays per IOSTANDARD, drive and slew; IDELAY and ODELAY taps; ILOGIC, OLOGIC and SERDES arcs | One design per standard; port-to-register paths with zero external delay |
| Hard-block boundaries | Arcs at GT, PCIe and PS7 interface pins only | Boundary paths; internal timing of hard blocks is not modelled |
| Speed grades and corners | Every row above for each speed grade, including low-power variants, at slow-max and fast-min | The same experiments rerun per grade; both corners read from one routed design where Vivado allows it |
| Silicon reference | Ring-oscillator frequencies and carry-chain delay-line readings per board, with die temperature | Hardware farm; used to check model shape and measure guard band |

### How it is collected

Experiment types, cheapest first:

1. **Query runs (no compile):** dump speed-model and timing-arc properties for every tile type, grade and corner. This gives the element list and starting values.
2. **Path sweeps:** placed-and-routed micro-designs with hundreds of independent register-to-register paths per compile, each through a chosen PIP sequence with fixed routes. Full-detail `report_timing` gives per-element sequences; the regression solver fits element delays.
3. **Load sweeps:** the same paths with varied fanout and branch wires, to fit load dependence.
4. **Configuration sweeps:** cell arcs and MMCM/PLL behaviour across the attribute space, reusing the bit-fuzzing designs.
5. **Whole-design checks:** open-flow designs converted to Vivado checkpoints with RapidWright, then Vivado STA against the in-house STA, path by path.
6. **Silicon runs:** ring oscillators and delay lines on the farm, logged with temperature.

Every bit-fuzzing compile also writes its timing reports to the artifact store. That costs almost nothing extra, so timing data accumulates from the first fuzzing run.

### Model and storage

- **Model form:** per element, an intrinsic delay plus an RC (Elmore-style) load term, fitted per tile type, grade and corner. Elements whose residuals stay high fall back to lookup tables.
- **Rounding:** Vivado prints delays at limited precision, so the solver treats each reported value as an interval. Systems are kept heavily over-determined.
- **Storage:** timing sits in the device database beside the bit mappings, with the same provenance. Confidence levels: fitted → held-out verified → STA-verified on full designs → silicon-checked.

### STA engine

The in-house STA must match Vivado's semantics: setup and hold at both corners, CPPR, generated clocks derived through MMCM and PLL, clock uncertainty and jitter. It needs a serious XDC subset: clocks, generated clocks, I/O delays, false paths, multicycle paths, clock groups. The placer and router use the same engine, so optimisation and sign-off see the same numbers, and the router fixes hold violations.

### Validation

1. Element fits reproduce delays on held-out micro-design paths.
2. Whole-design path delays agree with Vivado STA within the agreed error budget at both corners. This is the phase-5 gate.
3. Silicon measurements sit inside the guard band that Vivado's numbers imply.

Agents design the sweeps, write parsers for Vivado's report formats, map Vivado speed-model names to database elements, and investigate high-residual paths. The regression solver does the fitting.

## First targets

Start with one Artix-7 die and one Spartan-7 die: same tile architecture, different grids, cheap boards, and prjxray-db as an answer key. Add features family by family after that.

| Order | Part | Example board | What it adds |
| --- | --- | --- | --- |
| 1 | xc7a35t / xc7a50t | Basys 3, Arty A7-35T | Core CLB, routing, BRAM, DSP, HR I/O, clocking. Small die, fast compiles. Project X-Ray treats these together, as far as I know. |
| 2 | xc7s50 | Arty S7-50 | Same tile types on a different grid, no transceivers. Tests transfer: how few Vivado runs does a second part need? |
| 3 | xc7a100t or xc7a200t | Arty A7-100T, Nexys A7 | Larger grid, GTP transceivers, more clock regions. |
| 4 | xc7z020 | PYNQ-Z2 | The PS7 boundary tiles and Zynq configuration flow. |
| 5 | xc7k325t | Genesys 2 or low-cost third-party boards | GTX transceivers and HP I/O banks with DCI. |
| 6 | Zynq UltraScale+ (K26) | Kria KV260 | First UltraScale+ part: where the open-tool gap actually is. |

Buy two or three boards of each early target so the hardware farm can run tests in parallel and survive a dead board.

## Milestones and success metrics

Phases 1 to 4 are a few months for one strong engineer working with agents, as a rough estimate; hard blocks and timing are where the years go.

```mermaid
flowchart TB
    P1["1 · Bitstream layer and device model<br/>Rust packet/frame crate; Artix-7 grid and routing from Vivado"]
    G1{{"Gate: every Vivado bitstream<br/>parses and rewrites bit-exact"}}
    P2["2 · Core fuzzing on xc7a35t / xc7a50t<br/>Bits and timing for CLB, routing, BRAM, DSP, HR I/O, clocking"]
    G2{{"Gate: blind run matches<br/>prjxray-db on core tiles"}}
    P3["3 · Transfer to xc7s50 and xc7a100t / 200t<br/>Measure how few Vivado runs a second part needs; add GTP"]
    G3{{"Gate: second part solved for<br/>a fraction of the first's runs"}}
    P4["4 · Decompiler and open flow on hardware<br/>Bitstream ↔ netlist bit-exact; nextpnr-xilinx builds on the farm"]
    G4{{"Gate: open-flow designs boot<br/>and pass functional tests"}}
    P5["5 · Hard blocks and STA sign-off<br/>PS7, GTX, HP I/O; in-house STA checked against Vivado"]
    G5{{"Gate: timing agrees with<br/>Vivado STA within agreed error"}}
    P6["6 · UltraScale+ (K26)<br/>Same harness, new family; the open-tool gap is largest here"]
    G6{{"Gate: real US+ designs<br/>round-trip bit-exact"}}
    P1 --> G1 --> P2 --> G2 --> P3 --> G3 --> P4 --> G4 --> P5 --> G5 --> P6 --> G6
```

Four numbers track progress across all phases: recall and precision against prjxray-db, Vivado-hours per solved tile type, the share of mappings that are hardware-verified, and the time from a new part to a working open-flow design.

## Value along the way

The project delivers improvements from phase 2 onward, not only once an in-house P&R exists. The early wins are things Vivado does slowly or not at all; competing with Vivado on Fmax and utilisation comes last.

| Deliverable | Available from | Builds on | Improvement over existing tools |
| --- | --- | --- | --- |
| Fast bitstream patching | Phase 2 | CLB and BRAM bit mappings | Change LUT contents, BRAM init or constants in seconds, without re-implementing in Vivado |
| Readback state snapshots | Phase 2 | State-bit map (logic location file) + readback tool from the harness | Every flip-flop and BRAM captured and named, with no ILA probes chosen in advance and no recompile |
| Database fixes upstream | Phase 2 | Round-trip-verified mappings | Closes known openXC7 mismatches in LUTRAM, BRAM and clocking |
| AI-extraction benchmark | End of phase 2 | Blind run scored against prjxray-db | Shows agents rebuilding a hardware database at a measured Vivado-hours cost |
| Bitstream verification | Phase 4 | Decompiler + formal equivalence against RTL | Checks that a bitstream implements its source: supply chain, trojan detection, Vivado bugs |
| SEU criticality analysis | Phase 4 | Decompiler + full routing bits | Ranks configuration bits by effect on the design and drives targeted fault injection; Vivado's essential bits only say which bits are used |
| Module relocation | Phase 4 | Tile-relative mappings | Moves partial-reconfiguration modules between compatible regions at bitstream level |
| Timing-driven open flow | Phases 3–5 | Extracted timing + STA engine plugged into nextpnr-xilinx | Real timing-driven placement and routing, hold awareness and credible STA in the open flow |
| Full XDC support | Phase 5 | STA engine | Generated clocks through MMCM/PLL, I/O delays, false and multicycle paths in the open flow |
| In-house P&R | After phase 6 | Database + timing + STA | Second-scale compiles, deterministic output, true incremental builds, GPU placement, an agent-drivable API |
| Timing-driven synthesis | After in-house P&R | Timing model | Better LUT mapping and DSP/BRAM inference than Yosys's delay-unaware flow |

Pick one early deliverable to pursue in parallel with extraction, so the project shows value before P&R. Bitstream verification plus SEU criticality analysis is the most distinctive option; fast patching plus readback debugging is the most practical for day-to-day developers.

## Open questions

- [ ] Does the free Vivado edition cover every target part, including xc7k325t and K26?
- [ ] Legal review of the clean-room rule and AMD's EULA before any public release.
- [ ] Licence for the database and code: public domain like prjxray-db, or permissive with attribution?
- [ ] Contribute upstream to openXC7 and prjxray-db, or publish as a separate project with interop?
- [ ] How many Vivado workers fit on available machines, and what is the Vivado-hours budget per family?
- [ ] Run the orchestration on the in-house agent platform, or keep it standalone?
- [ ] In-house place and route: build it, or invest in nextpnr instead?
- [ ] Timing error budget against Vivado STA: what per-path and worst-path error counts as agreement?
- [ ] Which speed grades and corners first? The grades on the boards bought, at slow-max and fast-min, is the minimum.
- [ ] Can timing numbers derived from Vivado's models be published, or only the extraction tooling?
- [ ] Which early deliverable runs in parallel with extraction: verification plus SEU analysis, or fast patching plus readback debugging?
