---
name: xc7-bitstream-verification
description: Run and review Xilinx 7-series bitstream extraction experiments, evaluate mapping coverage, verify bitstream predictions, and assess timing and release gates for the Basys 3 project.
---

# Verify 7-series bitstream experiments

Use the Basys 3 part `xc7a35tcpg236-1` and the installed Vivado 2026.2 SW build 6713330 for the current milestone. Record any change in part, speed grade, tool build, or experiment scope before comparing results.

## Design the experiment

- Enumerate the relevant legal feature settings and interactions. Record the finite set being measured, including exclusions and the reason for each exclusion. Use positive and negative controls where they distinguish competing explanations.
- Fix placement, effective physical pin mapping, routing, and bitstream options when changing a configuration feature. Record those controls from Vivado. When testing transfer, state which of those dimensions changes and keep the others comparable.
- Preserve the physical PIP choice when multiple switches connect the same pair of routing nodes. Before accepting a replay with an explicit switch replacement, verify the unedited checkpoint round trip, the PIPs on each affected net, and the complete signed frame delta.
- In a directed route test, check the requested switch's destination node and the rest of the proposed route against nodes occupied by other nets. If a required node is occupied, move the test to an independent tile and compare the complete signed frame change there.
- If an O6 fixture leaves the slice through the side mux, use the same slice's secondary flip-flop to occupy that mux. Check the source wire in Vivado before counting a switch comparison.
- For clock-to-fabric tests, record the local HCLK leaf and the GFAN or CLK selector from the routed checkpoint. Vivado can assign different local leaf numbers to the selected BUFG channels.
- For fabric-driven clock or reset selectors, keep the route tail from the selector to the fixed register pin. If Vivado's path search cannot reach a source wire, use the known device wire aliases and directed PIPs to propose paths. Check ownership in the actual checkpoint and verify the physical switches Vivado uses.
- Derive rules from the designated extraction runs. Record transfer predictions before checking their results. Use independent settings, placements, or designs for verification. A Project X-Ray lookup used to translate frame addresses or select a test is a dependency of that result. Refer to it as a blind comparison only when the predicted behavior was derived independently.
- Use `vivado/run.sh` and `vivado/run-lut-sweep.sh` for the LUT probe, then `vivado/verify_lut_sweep.py` to verify byte-exact round trips and the held-out combination. For other feature families, adapt the same controlled comparison.

## Account for bits and measure coverage

- Track frame address, word, and bit. Mark each position as mapped, verified format overhead, changed but unexplained, or unobserved. Use compact ranges and sparse masks where appropriate. Apply an overhead mask only with documented or experimentally verified justification. Keep unobserved positions distinct from proven constants and reserved fields.
- Test transfer at another independent placement or design before extending a mapping claim. Preserve per-instance scope for evidence that applies to a single site or input-pin assignment. Log unresolved ambiguity when features cannot yet be varied independently.
- Report verified legal values out of declared legal values, unexplained observed changes, held-out matches out of attempts, and Vivado runtime. State the denominator and coordinate scope. Use these counts to decide where the next run can add evidence.
- Use `openxc7/run-build.sh` and `openxc7/build-ledger.py` to identify features in actual open builds. Prioritize missing or unverified features that recur in the target designs. Project X-Ray attribution, independent checks of our mappings, whole bitstream generation by our encoder, and hardware verification each require their own evidence.
- When Vivado verifies a legal setting and the open build rejects it, record which stage rejected it. Verify a change through normal synthesis, packing, routing, assembly, and the Rust payload comparison on an independent placement before marking that workflow supported.
- Rank compiled designs against the current physical position ledger before starting replays. Use the routing template table to target the remaining named switch families when broad fixtures mainly repeat choices already covered. Report the newly verified physical coordinates and the number of newly verified templates.
- For an implicit switch, record the routed physical PIP and verify the full controlled frame delta. Attribute changes to the directly measured features, such as LUT INIT in the default VCC fixture. Track the implicit switch as routing evidence with zero dedicated bits in that scope.
- Use `openxc7/inventory-device.py` to measure device-wide coverage against the part's frame addresses. Record upstream candidate mappings, open-build observations, Vivado cross-checks, controlled coverage, and exclusions as distinct evidence. Build coverage and known tile geometry alone do not establish the role of untested positions.
- Use `vivado/audit_essential_bits.py` to prioritize essential positions after the EBC and bitstream frame images agree. Treat an essential flag on a clear bit as a candidate for a controlled experiment and record the scope of the design that flagged it. Check whether Vivado flags an entire window when a primitive is present. Keep the positions pending until individual settings provide evidence of their roles.
- For timing, run `vivado/run-timing-probe.sh` and compare Vivado and nextpnr on identical routed paths and constraints at the recorded corners. Track setup and hold separately, including median, 95th-percentile and maximum absolute error. Include independent cross-column paths when testing a propagation-delay fit across CLB types. To measure false passes and false failures, use `openxc7/compare-clb-slack.py` with both passing and failing Vivado paths under a tightened setup period or added hold uncertainty. Save predictions before running Vivado and report which clock and cell checks the estimates use. Treat board measurements as a separate verification level.
- If using timing bounds to select which paths need reference checks, derive the overestimate and underestimate limits from earlier independent builds with `openxc7/bound-clb-slack.py`. Freeze them before the held-out run. Count paths sent for reference checks, every false pass and false failure, and every measured slack outside the empirical bounds.

## Close the batch and record evidence

- Stop the batch when the scoped legal values have evidence and the independent predictions pass with zero unexplained observed changes. If the runs cannot distinguish an ambiguity, record it and change the experiment. Release claims also require exact reconstruction of held-out designs and physical programming, masked readback, and functional checks for the supported board scope.
- When the Basys 3 is connected, begin the board checks with a small held-out design whose software reconstruction already passes. Track board results alongside the ongoing device inventory.
- Close the device ledger only after every addressable position has a supported role or an evidenced exclusion, and the declared feature settings and interactions have independent coverage. Keep missing roles and effects unresolved while they lack evidence, even when a build produces zero unexplained differences.
- Keep reusable generators and validators in the harness repository. Store accepted mapping records and their scope in `open-xilinx-bitstream-definitions`. Include part, site or tile type, effective pins when relevant, tool build, input and artifact hashes, comparison dependencies, and verification level.
- Keep generated bitstreams, logs, reports, and one-off scripts in ignored `runs/` or `scratch/`. Record enough source and artifact provenance to reproduce the evidence from the two repositories.
