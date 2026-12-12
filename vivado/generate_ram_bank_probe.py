#!/usr/bin/env python3
"""Generate deterministic parallel RAMB36 probes for Vivado-visible sites."""

import argparse
import csv
from pathlib import Path
import re


def number_key(name):
    x, y = re.fullmatch(r"RAMB36_X([0-9]+)Y([0-9]+)", name).groups()
    return int(y), int(x)


def generate(sites, path):
    with path.open("x") as source:
        source.write(f"""
module ram_bank_probe(input wire clk, input wire switch0, input wire switch1, output wire led);
    reg [9:0] address = 0;
    always @(posedge clk)
        address <= switch0 ? 0 : address + 1;

    wire [{len(sites) - 1}:0] outputs;
    assign led = ^outputs ^ switch1;
""")
        for number, site in enumerate(sites):
            source.write(f"""
    wire [31:0] read_{number};
    (* DONT_TOUCH = "TRUE", LOC = "{site}" *)
    RAMB36E1 #(
        .RAM_MODE("TDP"), .READ_WIDTH_A(36), .WRITE_WIDTH_A(0),
        .READ_WIDTH_B(0), .WRITE_WIDTH_B(0), .DOA_REG(0), .DOB_REG(0)
    ) ram_{number} (
        .CLKARDCLK(clk), .ENARDEN(1'b1),
        .ADDRARDADDR({{1'b1, address, 5'b0}}),
        .DIADI(32'b0), .DIPADIP(4'b0), .WEA(4'b0),
        .RSTRAMARSTRAM(1'b0), .RSTREGARSTREG(1'b0), .REGCEAREGCE(1'b0),
        .CLKBWRCLK(1'b0), .ENBWREN(1'b0), .ADDRBWRADDR(16'b0),
        .DIBDI(32'b0), .DIPBDIP(4'b0), .WEBWE(8'b0),
        .RSTRAMB(1'b0), .RSTREGB(1'b0), .REGCEB(1'b0),
        .CASCADEINA(1'b0), .CASCADEINB(1'b0),
        .INJECTDBITERR(1'b0), .INJECTSBITERR(1'b0),
        .DOADO(read_{number})
    );
    assign outputs[{number}] = read_{number}[{number % 32}];
""")
        source.write("endmodule\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sites", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--batch-size", type=int, default=25)
    args = parser.parse_args()
    if args.batch_size < 1:
        parser.error("Batch size must be positive")
    with args.sites.open() as source:
        sites = sorted({row["site"] for row in csv.DictReader(source, delimiter="\t")
                        if row["site_type"] == "RAMBFIFO36E1" and row["prohibit"] == "0"},
                       key=number_key)
    if not sites:
        raise ValueError("Site inventory has no available RAMB36 locations")
    args.output.mkdir()
    for start in range(0, len(sites), args.batch_size):
        group = sites[start:start + args.batch_size]
        folder = args.output / f"batch{start // args.batch_size + 1}"
        folder.mkdir()
        generate(group, folder / "ram_bank_probe.v")
        (folder / "sites.txt").write_text("\n".join(group) + "\n")
        print(f"{folder}: {len(group)} sites")


if __name__ == "__main__":
    main()
