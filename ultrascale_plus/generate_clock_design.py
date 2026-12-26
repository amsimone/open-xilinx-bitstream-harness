#!/usr/bin/env python3
"""Write a random design that uses the clock network: <seed> <grid.json> <output folder> [managers]

Global clocks leave a clock tile on one of 24 tracks. The part is split into an upper and a lower half, and a track carries at most
one clock in each. Every clock has a random buffer (BUFGCE, BUFGCE_DIV or BUFGCTRL with random settings) at a random place, a random
root region and one to three flip-flops in each of some random regions. Its source is a flip-flop, another buffer or, with managers,
an output of an MMCM or a PLL.
The design needs no pads. Output: design.v and regions.tcl, which build_design.tcl reads.
"""

from collections import defaultdict
import json
from pathlib import Path
import random
import re
import sys

STARTUP = """  STARTUPE3 startup (.CFGMCLK(main), .GSR(1'b0), .GTS(1'b0), .KEYCLEARB(1'b1), .PACK(1'b0), .USRCCLKO(1'b0), .USRCCLKTS(1'b1),
    .USRDONEO(1'b1), .USRDONETS(1'b1), .FCSBO(1'b1), .FCSBTS(1'b1), .DO(4'd0), .DTS(4'd15));
"""


def main():
    seed, grid, folder = sys.argv[1], json.loads(Path(sys.argv[2]).read_text()), Path(sys.argv[3])
    managers = sys.argv[4:] == ["managers"]
    r = random.Random(f"clock {seed}")
    buffers, slices = defaultdict(lambda: defaultdict(list)), defaultdict(list)
    for name, tile in sorted(grid.items()):
        for site, kind in tile["sites"].items():
            if tile["type"] == "CMT_L" and kind in ("BUFGCE", "BUFGCE_DIV", "BUFGCTRL", "MMCM", "PLL"):
                buffers[tile["clock_region"]][kind].append(site)
            elif kind.startswith("SLICE") and tile["clock_region"]:
                slices[tile["clock_region"]].append(site)
    index = lambda site: int(re.search(r"Y(\d+)$", site)[1])
    for places in buffers.values():
        for sites in places.values():
            sites.sort(key=index)
    lower = lambda region: int(region[-1]) < 3
    lines, constraints, sources, enables = [], [], [], ["1'b1"]
    bit = lambda: f"1'b{r.randrange(2)}"
    clocks, state = [], 0

    def flip_flop(clock, region):
        nonlocal state
        site = slices[region].pop(r.randrange(len(slices[region])))
        lines.append(f'  (* LOC = "{site}", DONT_TOUCH = "TRUE" *) FDRE f{state} (.C({clock}), .CE(1\'b1), .R(1\'b0), .D(s[{r.randrange(max(state, 1))}] ^ s[{state}]), .Q(s[{state}]));')
        state += 1
        return f"s[{state - 1}]"

    # The base clock drives flip-flops everywhere. They are the sources of the other clocks.
    base = r.choice(sorted(buffers))
    track = r.randrange(24)
    lines.append(f'  (* LOC = "{buffers[base]["BUFGCE"][track]}", DONT_TOUCH = "TRUE" *) BUFGCE b0 (.I(main), .CE(1\'b1), .O(c[0]));')
    regions = sorted(slices)
    fabric = {region: [flip_flop("c[0]", region) for _ in range(4)] for region in regions}
    used = {(base, track)}
    count, manager_outputs = 1, defaultdict(list)
    if managers:
        number = 0
        for region in sorted(buffers):
            for kind in ("MMCM", "PLL"):
                for site in buffers[region][kind]:
                    if r.random() < 0.6:
                        outputs = [f"CLKOUT{i}" + b for i in range(4 if kind == "MMCM" else 2) for b in ("", "B")] + (["CLKOUT4", "CLKOUT5", "CLKOUT6"] if kind == "MMCM" else [])
                        divide = r.randrange(4, 20)
                        settings = {"CLKFBOUT_MULT_F" if kind == "MMCM" else "CLKFBOUT_MULT": divide, "CLKIN1_PERIOD" if kind == "MMCM" else "CLKIN_PERIOD": f"{round(divide / 1.0, 3)}"} | \
                                   {("CLKOUT0_DIVIDE_F" if kind == "MMCM" and i == 0 else f"CLKOUT{i}_DIVIDE"): r.randrange(2, 100) for i in range(7 if kind == "MMCM" else 2)}
                        lines.append(f"  wire [{len(outputs) - 1}:0] m{number}; wire fb{number};")
                        ports = [f".{name}(m{number}[{i}])" for i, name in enumerate(outputs)] + [f".CLKFBOUT(fb{number})", f".CLKFBIN(fb{number})", ".RST(1'b0)", ".PWRDWN(1'b0)"]
                        ports.append((".CLKIN1" if kind == "MMCM" else ".CLKIN") + "(c[0])")
                        ports += [".CLKIN2(1'b0)", ".CLKINSEL(1'b1)"] if kind == "MMCM" else [".CLKOUTPHYEN(1'b0)"]
                        lines.append(f'  (* LOC = "{site}", DONT_TOUCH = "TRUE" *) {"MMCME4_ADV" if kind == "MMCM" else "PLLE4_ADV"} #({", ".join(f".{k}({v})" for k, v in settings.items())}) p{number} ({", ".join(ports)});')
                        manager_outputs[region] += [f"m{number}[{i}]" for i in range(len(outputs))]
                        number += 1
    for half in (True, False):
        homes = [region for region in sorted(buffers) if lower(region) == half]
        reach = [region for region in regions if lower(region) == half]
        free = [t for t in range(24) if t != track]
        r.shuffle(free)
        special = r.randrange(2, 5)  # clocks of BUFGCTRL and BUFGCE_DIV, for which Vivado takes a free track
        blocked = defaultdict(set)
        plan = []
        for _ in range(special):
            home, kind = r.choice(homes), r.choice(["BUFGCTRL", "BUFGCE_DIV"])
            k = r.randrange(len(buffers[home][kind]))
            if (home, kind, k) in used:
                continue
            used.add((home, kind, k))
            blocked[home] |= {3 * k, 3 * k + 1, 3 * k + 2} if kind == "BUFGCTRL" else {6 * k + i for i in range(6)}
            plan.append((home, kind, buffers[home][kind][k]))
        for t in free[:r.randrange(10, 22 - special)]:
            home = r.choice(homes)
            if t not in blocked[home] and (home, t) not in used:
                plan.append((home, "BUFGCE", buffers[home]["BUFGCE"][t]))
        r.shuffle(plan)
        previous = defaultdict(list)
        for home, kind, site in plan:
            def source():
                if manager_outputs[home] and r.random() < 0.6:
                    return manager_outputs[home].pop(r.randrange(len(manager_outputs[home])))
                if previous[home] and r.random() < 0.3:
                    return r.choice(previous[home])
                return r.choice(fabric[r.choice([region for region in reach])])
            enable = lambda: r.choice(["1'b1", "1'b1", r.choice(fabric[r.choice(reach)])])
            attributes = f'(* LOC = "{site}", DONT_TOUCH = "TRUE" *)'
            if kind == "BUFGCE":
                lines.append(f'  {attributes} BUFGCE #(.CE_TYPE("{r.choice(["SYNC", "ASYNC"])}"), .IS_CE_INVERTED({bit()}), .IS_I_INVERTED({bit()})) b{count} (.I({source()}), .CE({enable()}), .O(c[{count}]));')
            elif kind == "BUFGCE_DIV":
                lines.append(f'  {attributes} BUFGCE_DIV #(.BUFGCE_DIVIDE({r.randrange(1, 9)}), .IS_CE_INVERTED({bit()}), .IS_CLR_INVERTED({bit()}), .IS_I_INVERTED({bit()})) b{count} (.I({source()}), .CE({enable()}), .CLR({enable()}), .O(c[{count}]));')
            else:
                preselect = r.choice(["TRUE", "FALSE"])
                names = ("CE0", "CE1", "I0", "I1", "IGNORE0", "IGNORE1", "S0", "S1")
                settings = [f".INIT_OUT({r.randrange(2)})", f'.PRESELECT_I0("{preselect}")', f'.PRESELECT_I1("{r.choice(["TRUE", "FALSE"]) if preselect == "FALSE" else "FALSE"}")'] + [f".IS_{name}_INVERTED({bit()})" for name in names]
                lines.append(f'  {attributes} BUFGCTRL #({", ".join(settings)}) b{count} ({", ".join(f".{name}({source() if name in ("I0", "I1") else enable()})" for name in names)}, .O(c[{count}]));')
            if not (kind == "BUFGCE" and r.random() < 0.05):
                loads = r.sample(reach, r.choice([1, 1, 2, 3, 4, len(reach)]))
                for region in loads:
                    for _ in range(r.randrange(1, 4)):
                        flip_flop(f"c[{count}]", region)
                if r.random() < 0.7:
                    constraints.append(f"set_property USER_CLOCK_ROOT {r.choice([region for region in reach if region[1] != '0' or all(load[-1] in '45' for load in loads)])} [get_nets c[{count}]]")
            previous[home].append(f"c[{count}]")
            count += 1
    text = [f"// Random clock design {seed}.", "module top ();", "  wire main;", f"  (* DONT_TOUCH = \"TRUE\" *) wire [{count - 1}:0] c;", f"  (* DONT_TOUCH = \"TRUE\" *) wire [{state - 1}:0] s;", STARTUP.rstrip()] + lines + ["endmodule", ""]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "design.v").write_text("\n".join(text))
    (folder / "regions.tcl").write_text("\n".join(["set_property CLOCK_DEDICATED_ROUTE FALSE [get_nets -quiet -hierarchical]"] + constraints) + "\n")
    print(count, "clocks,", state, "flip-flops")


if __name__ == "__main__":
    main()
