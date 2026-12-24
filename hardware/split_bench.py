"""Split the testbench tb.v in this folder into split/<variant>/tb.v. simulate_bench.sh calls it."""

from pathlib import Path
import re

lines = Path("tb.v").read_text().split("\n")
variant = {found[1]: found[2].split("-")[0] for line in lines if (found := re.search(r'f(\d+) = \$fopen\("(.+?)\.out"', line))}
instance = re.compile(r"\b[mvicofpqdex](\d+)(?:_\w+)?\b")
owner = [found[1] if (found := instance.search(line)) else None for line in lines]
for name in sorted(set(variant.values())):
    folder = Path("split") / name
    folder.mkdir(parents=True, exist_ok=True)
    text = "\n".join(line for line, who in zip(lines, owner) if who is None or variant.get(who) == name)
    (folder / "tb.v").write_text(text.replace('$readmemb("', '$readmemb("../../').replace('$fopen("', '$fopen("../../'))
