#!/usr/bin/env python3
"""Classify every Basys 3 bit-table row that changed between two Project X-Ray database revisions.

A row counts as matching only when its signed tokens agree with an accepted record or with a passed
vivado/verify_upstream_update.py run. Overlap with a record's frame mask is not agreement.
"""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import subprocess

PART = "xc7a35tcpg236-1"
PERFORMANCE = [f"basys3-mmcm-performance-{name}.json" for name in
               ("clock-matrix-x1y0", "clock-matrix-x1y1", "feedback-x1y0", "feedback-x1y1", "clock-x1y0", "clock-x1y1")]


def git(repository, *arguments):
    return subprocess.check_output(["git", "-C", repository, *arguments], text=True)


def tables(repository, revision):
    names = [name for name in git(repository, "ls-tree", "--name-only", revision, "artix7/").split()
             if name.startswith("artix7/segbits_") and "origin_info" not in name]
    return {(Path(name).stem.removeprefix("segbits_").upper(), row[0]): sorted(row[1:])
            for name in names for line in git(repository, "show", f"{revision}:{name}").splitlines() if (row := line.split())}


def templates(tokens):
    """A register-bank template (minor_word_bit_value) list as {token: value}."""
    return {f"{m}_{int(w) * 32 + int(b)}": int(v) for m, w, b, v in (token.split("_") for token in tokens)}


class Records:
    def __init__(self, definitions, grid, run, icap, clock_io):
        self.root, self.grid, self.used = definitions / "devices" / PART, grid, set()
        self.run = json.loads(run.read_text())
        self.cases = [case for design in self.run["designs"].values() for case in design.values()]
        self.sources = {}
        self.clock_io = json.loads(clock_io.read_text())
        for path in sorted(self.root.glob("basys3-phaser-perfclk-*.json")):
            for feature, tokens in json.loads(path.read_text()).get("source_features", {}).items():
                self.sources.setdefault(feature, []).append((path.name, sorted(tokens)))
        self.icap = icap
        self.pattern_recorded, self.pattern_predicted = set(), set()

    def load(self, name):
        self.used.add(name)
        return json.loads((self.root / name).read_text())

    def positions(self, kind, tokens):
        for tile in self.grid.values():
            if tile["type"].upper() == kind:
                block = tile["bits"]["CLB_IO_CLK"]
                yield [f"{int(block['baseaddr'], 16) + int(m):08x}_{block['offset'] + int(b) // 32:03d}_{int(b) % 32:02d}"
                       for m, b in (token.lstrip("!").split("_") for token in tokens)]

    def classify(self, kind, feature, tokens):
        name = feature.split(".", 1)[1]
        if not any(tile["type"].upper() == kind for tile in self.grid.values()):
            return "not-on-this-device", None
        if feature == "CFG_CENTER_MID.ICAP.IN_USE":
            fields = json.loads(self.icap.read_text())["source_fields"]
            self.used.add(self.icap.name)
            found, = self.positions(kind, tokens)
            site, = [key.split(".")[0] for key, values in fields.items() if key.endswith("IN_USE") and set(values) == set(found)]
            return "differs", f"The row holds only for {site}. The other site has three positions of its own."
        if feature == "CFG_CENTER_MID.DNA_PORT.IN_USE":
            found, = self.positions(kind, tokens)
            ok = set(self.load("basys3-config-center.json")["source_fields"]["DNA_PORT.IN_USE"]) == set(found)
            return ("matches-record" if ok else "differs"), None
        if feature == "MONITOR_BOT.XADC.IN_USE":
            presence = self.load("basys3-xadc-presence.json")["feature_token"]
            active = self.load("basys3-xadc-control-profile.json")["feature_token"]
            idle = self.run["designs"]["xadc-idle"]["reference"]["mismatches"]
            if sorted((presence, active)) != tokens or len(idle) != 1:
                raise ValueError("The XADC presence evidence changed")
            return "differs", f"{presence} marks presence. {active} is set only when a control input is driven, so an idle XADC leaves it clear."
        if name.startswith("XADC.ZINV_"):
            record = self.load(f"basys3-xadc-{name.removeprefix('XADC.ZINV_').lower()}-inversion.json")
            return ("matches-record" if [record["feature_token"]] == tokens else "differs"), None
        if name.startswith("XADC.INIT_"):
            register = name.removeprefix("XADC.")
            word = "config" if register.startswith("INIT_4") else "threshold"
            base, index = register[:-1].split("[")
            field = self.load(f"basys3-xadc-init-{word}-words.json")["field_positions"][f"{base}[{int(index)}]"]
            return ("matches-record" if [[field]] == list(self.positions(kind, tokens)) else "differs"), None
        if feature in self.clock_io["rows_incomplete"]:
            row = self.clock_io["rows_incomplete"][feature]
            return "incomplete", f"Vivado also sets {' '.join(sorted(set(row['complete']) - set(tokens)))}. See basys3-bufmr-inputs.json."
        if feature in self.clock_io["rows_confirmed"] and feature not in self.sources:
            return "matches-new-vivado-run", "basys3-database-clock-io-8d6875c.json"
        if kind in ("CMT_TOP_L_LOWER_B", "HCLK_CMT_L"):
            if feature in self.sources:
                self.used.update(name for name, _ in self.sources[feature])
                return ("matches-record" if all(value == tokens for _, value in self.sources[feature]) else "differs"), None
            found = [values[feature] for record in PERFORMANCE if feature in (values := self.load(record)["source_features"])]
            if not found:
                return "unverified", None
            return ("matches-record" if all(sorted(value) == tokens for value in found) else "differs"), None
        if kind in ("DSP_L", "DSP_R"):
            _, slot, setting = name.split(".")
            if setting == "SEL_PATTERN_C":
                sweep = self.load("basys3-dsp-attribute-values.json")["positions"]
                recorded = {key for key, value in sweep.items()
                            if value["attribute"] == "SEL_PATTERN" and value["changed_by"] == ["SEL_PATTERN=C"] and not value["in_base"]}
                predicted = {key for keys in self.positions(kind, tokens) for key in keys}
                self.pattern_recorded, self.pattern_predicted = recorded, self.pattern_predicted | predicted
                # The die has DSP sites that this part cannot use, so some tiles have no record. main checks
                # that the four rows together account for every recorded position.
                ok = bool(predicted & recorded)
                return ("matches-record" if ok else "differs"), f"{len(predicted & recorded)} usable sites"
            model = self.load("basys3-dsp-register-bank-model.json")["templates"][f"{kind}.{slot[-1]}"]
            letter = setting[0].lower()
            one, two = templates(model[f"{letter}reg1"]), templates(model[f"{letter}reg2c2"])
            # Settings are relative to register count 0, where a position a component clears was set.
            state = {token: one.get(token, 1 - two[token]) for token in (t.lstrip("!") for t in tokens)}
            return ("matches-record" if all(state[t.lstrip("!")] == int(t[0] != "!") for t in tokens) else "differs"), None
        if name.endswith("LVDS_25.DIFF_TERM"):
            sweep = self.load("basys3-io-differential-standards.json")["positions"]
            required = [token for token in tokens if token[0] != "!"]
            pairs = [[Counter(case.split("/")[-1] for case in sweep.get(key, ())) for key in keys]
                     for keys in self.positions(kind, required)]
            # The sweep lists each pair's input and output run together, and an LVDS output sets these positions
            # too (LVDS_25.DRIVE.I_FIXED in the same table). Termination on the input run adds one more change than plain LVDS_25 at both positions.
            extra = [{cases["LVDS_25-DIFFTERM"] - cases["LVDS_25"] for cases in pair} for pair in pairs]
            bonded = [any(cases for cases in pair) for pair in pairs]
            ok = any(bonded) and all(change == ({1} if used else {0}) for change, used in zip(extra, bonded, strict=True))
            if kind == "LIOB33":
                control = templates(self.load("basys3-io-differential-v16-v17.json")["relative_controls"]["termination"])
                ok = ok and control == {token: 1 for token in required}
            return ("matches-record" if ok else "differs"), \
                f"{sum(bonded)} bonded pairs. Only the two set positions were compared, not the clear condition 38_64."
        if name.endswith("IN_ONLY"):
            return "follows-diff-term", "The row stopped requiring the two termination positions to be clear."
        if name.endswith("TMDS_33.IN_DIFF"):
            recorded = self.load("basys3-io-differential-input.json")["feature_assignments"].get(feature)
            if recorded:
                return ("matches-record" if sorted(recorded) == tokens else "differs"), None
        used = [case for case in self.cases if any(f.split(".", 1)[1] == name and f.startswith(kind) for f in case["features"])]
        if used:
            return ("matches-new-vivado-run" if not any(case["mismatches"] for case in used) else "differs"), f"{len(used)} cases"
        return "unverified", None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("repository", type=Path)
    parser.add_argument("old")
    parser.add_argument("new")
    parser.add_argument("--run", type=Path, required=True, help="verify_upstream_update.py verification.json")
    parser.add_argument("--icap", type=Path, required=True, help="verify_icap_sites.py record")
    parser.add_argument("--clock-io", type=Path, required=True, help="verify_upstream_clock_io.py record")
    parser.add_argument("--definitions", type=Path, default=Path(__file__).resolve().parents[2] / "open-xilinx-bitstream-definitions")
    args = parser.parse_args()
    before, after = tables(args.repository, args.old), tables(args.repository, args.new)
    grid = json.loads(git(args.repository, "show", f"{args.new}:artix7/xc7a50t/tilegrid.json"))
    records = Records(args.definitions, grid, args.run, args.icap, args.clock_io)
    if records.clock_io["database_revision"] != args.new or records.clock_io["rows_failed"]:
        raise ValueError("The clock and I/O run does not fit this comparison")
    tested = tables(args.repository, records.run["database_revision"])
    for feature in {feature for case in records.cases for feature in case["features"]}:
        tile, name = feature.split(".", 1)
        kind = grid[tile]["type"].upper()
        if tested[kind, f"{kind}.{name}"] != after[kind, f"{kind}.{name}"]:
            raise ValueError(f"{feature} changed after the revision that the Vivado run tested")
    result = {}
    for key in sorted(before.keys() | after.keys()):
        if before.get(key) == after.get(key):
            continue
        if key not in after:
            result[key[1]] = {"status": "removed", "before": before[key]}
            continue
        status, note = records.classify(*key, after[key])
        result[key[1]] = {"status": status, "tokens": after[key]} | ({"before": before[key]} if key in before else {}) | ({"note": note} if note else {})
    if records.pattern_predicted and not records.pattern_recorded <= records.pattern_predicted:
        raise ValueError("SEL_PATTERN=C has recorded positions outside the database rows")
    print(json.dumps({
        "part": PART, "database_before": args.old, "database_after": args.new, "status": "upstream-comparison",
        "scope": "Changed segbits rows of the Artix-7 database, compared by signed tokens. Pseudo-PIP and mask tables are not included.",
        "counts": dict(sorted(Counter(row["status"] for row in result.values()).items())), "rows": result,
        "records_sha256": {name: sha256((args.icap if name == args.icap.name else records.root / name).read_bytes()).hexdigest()
                           for name in sorted(records.used)},
        "vivado_run_database": records.run["database_revision"], "vivado_run_sha256": sha256(args.run.read_bytes()).hexdigest(),
        "clock_io_run_sha256": sha256(args.clock_io.read_bytes()).hexdigest()}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
