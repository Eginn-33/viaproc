#!/usr/bin/env python3
"""统计语料里出现过的所有 IR 操作和类型写法（只读）。"""
import json
import re
from collections import Counter
import sys
from pathlib import Path

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "corpus")
ops = Counter()
heads = Counter()
index = json.loads((OUT / "index.json").read_text())
for m in index:
    if m.get("opt_rc") != 0 or m["raw"]["procs"] != 1:
        continue
    for fn in ("raw.ir", "opt.ir"):
        for line in (OUT / m["tag"] / fn).read_text().splitlines():
            s = line.strip()
            mm = re.match(r"(?:ret\s+)?[\w.]+:\s*.+?\s=\s*(\w+)\(", s)
            if mm:
                ops[mm.group(1)] += 1
            elif s and not s.startswith("//"):
                heads[s.split("(")[0].split(" ")[0][:30]] += 1
print("OPS:", sorted(ops.items(), key=lambda kv: -kv[1]))
print("OTHER LINE HEADS:", heads.most_common(40))
