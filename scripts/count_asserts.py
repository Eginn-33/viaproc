#!/usr/bin/env python3
"""数每对 raw.ir / opt.ir 里 proc 顶层的 assert、cover、trace 节点各有多少（看优化器删了哪些）。
用法: count_asserts.py <语料目录> [...]"""
import re
import sys
from pathlib import Path

PAT = {k: re.compile(r"=\s*" + k + r"\(") for k in ("assert", "cover", "trace")}


def count(text):
    return {k: len(p.findall(text)) for k, p in PAT.items()}


tot = 0
for corpus in sys.argv[1:]:
    for d in sorted(Path(corpus).iterdir()):
        if not (d / "raw.ir").exists() or not (d / "opt.ir").exists():
            continue
        a, b = count((d / "raw.ir").read_text()), count((d / "opt.ir").read_text())
        if a["assert"] != b["assert"]:
            tot += 1
            print(f"{d.name[:70]:70s} assert {a['assert']}->{b['assert']}  cover {a['cover']}->{b['cover']}  trace {a['trace']}->{b['trace']}")
print("断言数量变了的配对:", tot)
