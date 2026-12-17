#!/usr/bin/env python3
"""Generate a Basys 3 probe that uses every bonded single-ended I/O pin.

Each bank receives one I/O standard family (one VCCO), chosen at random from the
LVCMOS and LVTTL standards that the open assembler supports. Each pin then takes a
random role and random legal attributes:

  out_oddr   ODDR in OLOGIC drives an OBUF (random DDR_CLK_EDGE, SRTYPE, INIT)
  out_plain  a fabric flip-flop drives an OBUF
  tri_plain  IOBUF whose data comes from an ODDR and whose tristate from a fabric register
  in_iddr    IBUF feeds an IDDR in ILOGIC (SAME_EDGE or SAME_EDGE_PIPELINED, random SRTYPE; INIT 0, as Vivado
             copies INIT_Q1 and INIT_Q2 to Q3 and Q4 and nextpnr clears those)
  in_plain   IBUF feeds fabric logic
  in_idelay  IBUF feeds a fixed IDELAYE2 (random tap value, HIGH_PERFORMANCE_MODE and inversion)
             whose output feeds an IDDR (with --idelay)

Outputs take a random DRIVE and SLEW, and every pin a random PULLTYPE. All inputs
fold into the data of the outputs, so every pad stays observable. The clock enters
on W5 through a BUFG. The probe is for bitstream comparison only: its bank voltages
do not match the Basys 3 board, and it must not be programmed onto one.
"""
import argparse
import csv
import random
from collections import defaultdict
from pathlib import Path
import xc7target

PINS = xc7target.database(Path.home() / "openxc7") / xc7target.PART / "package_pins.csv"
# VCCO family -> {standard: DRIVE values}. Left out until nextpnr-xilinx encodes them as Vivado does:
# DRIVE 24 and LVCMOS12 DRIVE 12 (its DRIVE check tests the cell type PAD for IOB33 and so applies the
# IOB18 rules), LVCMOS33 DRIVE 16 (Vivado sets LVCMOS33.DRIVE.I16, nextpnr LVCMOS33_LVTTL.DRIVE.I12_I16)
# and LVTTL DRIVE 12 (Vivado sets LVCMOS33_LVTTL.DRIVE.I12_I8, nextpnr I12_I16).
FAMILIES = {
    "3.3": {"LVCMOS33": (4, 8, 12), "LVTTL": (4, 8, 16)},
    "2.5": {"LVCMOS25": (4, 8, 12, 16)},
    "1.8": {"LVCMOS18": (4, 8, 12, 16)},
    "1.5": {"LVCMOS15": (4, 8, 12, 16)},
    "1.2": {"LVCMOS12": (4, 8)},
}
# Vivado sets STEPDOWN on every IOB of a bank below 2.5 V, nextpnr only on the used pads, so the
# low-voltage families go only to banks whose pads are all bonded.
LOW_VOLTAGE = ("1.8", "1.5", "1.2")
# With openxc7/nextpnr-xilinx-io-single-ended.patch nextpnr encodes these as Vivado does.
PATCHED_FAMILIES = {
    "3.3": {"LVCMOS33": (4, 8, 12, 16), "LVTTL": (4, 8, 12, 16, 24)},
    "2.5": {"LVCMOS25": (4, 8, 12, 16)},
    "1.8": {"LVCMOS18": (4, 8, 12, 16, 24)},
    "1.5": {"LVCMOS15": (4, 8, 12, 16)},
    "1.2": {"LVCMOS12": (4, 8, 12)},
}
# tri_plain drives the tristate from a fabric register. nextpnr packs a tristate ODDR into the TFF
# but encodes OSERDES.DATA_RATE_TQ.BUF, which Vivado reads as a pass-through.
ROLES = ("out_oddr", "out_plain", "tri_plain", "in_iddr", "in_plain")
PULLS = ("NONE", "PULLUP", "PULLDOWN", "KEEPER")
CLOCK_PIN = "W5"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--clock-family", default=None, help="force the family of the clock pin's bank")
    parser.add_argument("--patched-io", action="store_true",
                        help="for nextpnr with openxc7/nextpnr-xilinx-io-single-ended.patch: every DRIVE, "
                             "low-voltage standards in every bank, any IDDR INIT and DDR_CLK_EDGE")
    parser.add_argument("--idelay", action="store_true", help="add the in_idelay role")
    parser.add_argument("--serdes", action="store_true", help="add the out_oserdes and in_iserdes roles")
    args = parser.parse_args()
    roles = ROLES + (("in_idelay",) if args.idelay else ()) + (("out_oserdes", "in_iserdes") if args.serdes else ())
    families = PATCHED_FAMILIES if args.patched_io else FAMILIES
    rng = random.Random(args.seed)

    banks = defaultdict(list)
    # Project X-Ray places the IOI clock switches of the *_SING tiles outside the frame, so the
    # pins there take roles without I/O logic.
    single = set()
    pudc_banks = set()
    for row in csv.DictReader(PINS.open()):
        # The replay adds the PUDC_B pad's own configuration (vivado/basys3-pudc-b.fasm), so that pin stays unused.
        if row["site"].startswith("IOB_") and "PUDC_B" in row["pin_function"]:
            pudc_banks.add(row["bank"])
        if row["site"].startswith("IOB_") and "PUDC_B" not in row["pin_function"]:
            banks[row["bank"]].append(row["pin"])
            if "_SING_" in row["tile"]:
                single.add(row["pin"])
    # A bank whose 50 IOBs are all bonded (the PUDC_B pad included).
    full = {bank for bank, pins_ in banks.items() if len(pins_) + (bank in pudc_banks) >= 50}
    bank_family = {}
    for bank in sorted(banks):
        choices = [f for f in families if args.patched_io or bank in full or f not in LOW_VOLTAGE]
        bank_family[bank] = rng.choice(choices)
    if args.clock_family:
        clock_bank = next(b for b, pins in banks.items() if CLOCK_PIN in pins)
        bank_family[clock_bank] = args.clock_family

    pins = []
    for bank in sorted(banks):
        standards = families[bank_family[bank]]
        for pin in sorted(banks[bank]):
            if pin == CLOCK_PIN:
                continue
            standard = rng.choice(sorted(standards))
            role = rng.choice(("in_plain", "out_plain") if pin in single else roles)
            # Vivado's DRC (REQP-1582) rejects a PULLUP or PULLDOWN cell on an IOBUF pad, which is how
            # fasm2bels models the pull, so bidirectional pads take KEEPER or NONE.
            pulls = ("NONE", "KEEPER") if role.startswith("tri") else PULLS
            attrs = {"IOSTANDARD": standard, "PULLTYPE": rng.choice(pulls)}
            if not role.startswith("in"):
                attrs["DRIVE"] = str(rng.choice(standards[standard]))
                attrs["SLEW"] = rng.choice(("SLOW", "FAST"))
            pins.append((pin, bank, role, attrs))

    clock_standard = sorted(families[bank_family[next(b for b, p in banks.items() if CLOCK_PIN in p)]])[0]
    ins = [p for p in pins if p[2].startswith("in")]
    outs = [p for p in pins if not p[2].startswith("in")]
    v = ["// Generated by openxc7/generate-io-probe.py --seed %d" % args.seed,
         "module io_probe(input clk, %s);" % ", ".join(
             [f"input p_{p[0]}" for p in ins] + [f"output p_{p[0]}" for p in outs if not p[2].startswith("tri")]
             + [f"inout p_{p[0]}" for p in outs if p[2].startswith("tri")]),
         "  wire c;", "  BUFG bufg(.I(clk), .O(c));"]
    taps = []
    # Each IDDR and ODDR takes a routed set or reset from one of a few fabric registers. A constant
    # reset would leave the SR pin unrouted in the open build, while Vivado's replay routes ground to it.
    v.append("  reg [3:0] rst; always @(posedge c) rst <= {rst[2:0], ~rst[3]};")

    def reset(pin):
        # nextpnr maps both S and R to the site's SR pin, so only one of them is connected. The data
        # and tristate ODDRs of a pad share their OLOGIC site's SR pin and so take the same register.
        return f".{rng.choice(('R', 'S'))}(rst[{sum(map(ord, pin)) % 4}])"

    if any(p[2] == "in_idelay" for p in ins):
        # nextpnr replicates the IDELAYCTRL into every region with a delay line, as Vivado does, and
        # FASM2BELs finds each copy from its routed reference clock.
        v.append("  wire idelay_ready;")
        v.append("  IDELAYCTRL idelayctrl(.REFCLK(c), .RST(rst[0]), .RDY(idelay_ready));")
    for pin, _, role, _ in ins:
        if role == "in_idelay":
            v.append(f"  wire dly_{pin};")
            v.append(f'  IDELAYE2 #(.IDELAY_TYPE("FIXED"), .IDELAY_VALUE({rng.randint(0, 31)}), '
                     f'.HIGH_PERFORMANCE_MODE("{rng.choice(("TRUE", "FALSE"))}"), .DELAY_SRC("IDATAIN"), '
                     f'.REFCLK_FREQUENCY(200.0), .SIGNAL_PATTERN("{rng.choice(("DATA", "CLOCK"))}")) '
                     # The control pins of a FIXED delay stay unconnected: tied to constants, they gave
                     # ground routes that Vivado's replay could not keep.
                     f"idelay_{pin}(.IDATAIN(p_{pin}), .DATAOUT(dly_{pin}));")
        if role == "in_iserdes":
            # NETWORKING SDR: every control input that reaches the site through an INT IMUX wire is driven.
            width = rng.randint(2, 8)
            # With one clock enable FASM2BELs ties CE2 high, and an undriven CLKB is left without a driver;
            # Vivado's replay could route neither, so both are driven.
            num_ce = 2
            inits = ", ".join(f".INIT_Q{n}(1'b{rng.randint(0, 1)}), .SRVAL_Q{n}(1'b{rng.randint(0, 1)})"
                              for n in range(1, 5))
            qs = [f"iq{n}_{pin}" for n in range(1, width + 1)]
            v.append(f"  wire {', '.join(qs)};")
            v.append(f'  ISERDESE2 #(.INTERFACE_TYPE("NETWORKING"), .DATA_RATE("SDR"), .DATA_WIDTH({width}), '
                     f'.IOBDELAY("NONE"), .NUM_CE({num_ce}), .SERDES_MODE("MASTER"), {inits}) '
                     f"iserdes_{pin}(.CLK(c), .CLKB(c), .CLKDIV(c), .D(p_{pin}), .RST(rst[{sum(map(ord, pin)) % 4}]), "
                     f".CE1(rst[{(sum(map(ord, pin)) + 1) % 4}]), "
                     + (f".CE2(rst[{(sum(map(ord, pin)) + 2) % 4}]), " if num_ce == 2 else "")
                     + f".BITSLIP(rst[{(sum(map(ord, pin)) + 3) % 4}]), "
                     # Unconnected, these clock selects get a ground route behind the site inverter that
                     # FASM2BELs reads as a constant one, which Vivado's replay then cannot route.
                     + f".DYNCLKSEL(rst[{(sum(map(ord, pin)) + 2) % 4}]), .DYNCLKDIVSEL(rst[{(sum(map(ord, pin)) + 1) % 4}]), "
                     + ", ".join(f".Q{n}({q})" for n, q in enumerate(qs, 1)) + ");")
            taps += qs
            continue
        if role in ("in_iddr", "in_idelay"):
            source = f"dly_{pin}" if role == "in_idelay" else f"p_{pin}"
            # With OPPOSITE_EDGE Vivado leaves the unused Q3 and Q4 flip-flops at their defaults, while
            # nextpnr clears their INIT and SRVAL, so that edge mode is left out.
            edge = rng.choice(("SAME_EDGE", "SAME_EDGE_PIPELINED") + (("OPPOSITE_EDGE",) if args.patched_io else ()))
            sr = rng.choice(("SYNC", "ASYNC"))
            q1, q2 = (rng.randint(0, 1), rng.randint(0, 1)) if args.patched_io else (0, 0)
            v.append(f"  wire q1_{pin}, q2_{pin};")
            v.append(f'  IDDR #(.DDR_CLK_EDGE("{edge}"), .SRTYPE("{sr}"), .INIT_Q1(1\'b{q1}), '
                     f".INIT_Q2(1'b{q2})) iddr_{pin}(.C(c), .CE(1'b1), .D({source}), {reset(pin)}, "
                     f".Q1(q1_{pin}), .Q2(q2_{pin}));")
            taps += [f"q1_{pin}", f"q2_{pin}"]
        else:
            taps.append(f"p_{pin}")
    # A shift register over all input taps keeps every input observable.
    v.append(f"  reg [{len(taps) - 1}:0] s;")
    v.append("  always @(posedge c) s <= {s[%d:0], ^{%s}} ^ {%s};" % (
        len(taps) - 2, ", ".join(taps), ", ".join(taps)))
    for i, (pin, _, role, _) in enumerate(outs):
        a, b = f"s[{(2 * i) % len(taps)}]", f"s[{(2 * i + 1) % len(taps)}]"
        if role == "out_plain":
            v.append(f"  reg r_{pin}; always @(posedge c) r_{pin} <= {a} ^ {b}; assign p_{pin} = r_{pin};")
            continue
        if role == "out_oserdes":
            rate = rng.choice(("SDR", "DDR"))
            width = rng.randint(2, 8) if rate == "SDR" else rng.choice((4, 6, 8))
            # All eight data inputs are driven: nextpnr routes ground to the ones beyond DATA_WIDTH, where
            # Vivado ties them high.
            data = ", ".join(f".D{n}(s[{(2 * i + n) % len(taps)}])" for n in range(1, 9))
            v.append(f'  OSERDESE2 #(.DATA_RATE_OQ("{rate}"), .DATA_RATE_TQ("BUF"), .DATA_WIDTH({width}), '
                     f'.TRISTATE_WIDTH(1), .SERDES_MODE("MASTER"), .INIT_OQ(1\'b{rng.randint(0, 1)}), '
                     f".SRVAL_OQ(1'b{rng.randint(0, 1)})) oserdes_{pin}(.CLK(c), .CLKDIV(c), {data}, "
                     f".OCE(rst[{(sum(map(ord, pin)) + 1) % 4}]), .RST(rst[{sum(map(ord, pin)) % 4}]), "
                     # T1 to T4 are driven for the same reason as the ISERDESE2 clock selects.
                     + "".join(f".T{n}(rst[{(sum(map(ord, pin)) + n) % 4}]), " for n in range(1, 5))
                     + f".TCE(rst[{(sum(map(ord, pin)) + 3) % 4}]), .OQ(p_{pin}));")
            continue
        edge = rng.choice(("OPPOSITE_EDGE", "SAME_EDGE"))
        sr = rng.choice(("SYNC", "ASYNC"))
        data = f"d_{pin}"
        v.append(f"  wire {data};")
        v.append(f'  ODDR #(.DDR_CLK_EDGE("{edge}"), .SRTYPE("{sr}"), .INIT(1\'b{rng.randint(0, 1)})) '
                 f"oddr_{pin}(.C(c), .CE(1'b1), .D1({a}), .D2({b}), {reset(pin)}, .Q({data}));")
        if role == "out_oddr":
            v.append(f"  assign p_{pin} = {data};")
        else:
            t = f"t_{pin}"
            v.append(f"  wire o_{pin}; reg {t}; always @(posedge c) {t} <= {b} & ~{a};")
            v.append(f"  IOBUF iobuf_{pin}(.I({data}), .T({t}), .O(o_{pin}), .IO(p_{pin}));")
    # Fold the bidirectional pads' inputs back into the register so they stay observable.
    tri = [p[0] for p in outs if p[2].startswith("tri")]
    if tri:
        v.append("  reg u; always @(posedge c) u <= ^{%s};" % ", ".join(f"o_{p}" for p in tri))
        v[v.index("  always @(posedge c) s <= {s[%d:0], ^{%s}} ^ {%s};" % (
            len(taps) - 2, ", ".join(taps), ", ".join(taps)))] = (
            "  always @(posedge c) s <= {s[%d:0], ^{%s} ^ u} ^ {%s};" % (
                len(taps) - 2, ", ".join(taps), ", ".join(taps)))
    v.append("endmodule")

    x = [f"set_property -dict {{PACKAGE_PIN {CLOCK_PIN} IOSTANDARD {clock_standard}}} [get_ports clk]",
         "create_clock -period 10.000 [get_ports clk]"]
    for pin, _, _, attrs in pins:
        x.append("set_property -dict {PACKAGE_PIN %s %s} [get_ports p_%s]" % (
            pin, " ".join(f"{k} {v_}" for k, v_ in attrs.items()), pin))
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "probe.v").write_text("\n".join(v) + "\n")
    (args.output / "pins.xdc").write_text("\n".join(x) + "\n")
    with (args.output / "pins.tsv").open("w") as f:
        f.write("pin\tbank\tfamily\trole\tattributes\n")
        for pin, bank, role, attrs in pins:
            f.write(f"{pin}\t{bank}\t{bank_family[bank]}\t{role}\t{attrs}\n")
    roles = defaultdict(int)
    for p in pins:
        roles[p[2]] += 1
    print(f"{len(pins)} pins; banks {dict(sorted(bank_family.items()))}; roles {dict(roles)}")


if __name__ == "__main__":
    main()
