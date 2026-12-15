#!/usr/bin/env python3
"""比较两份语料目录：每个配对的 raw.ir、opt.ir 是否逐字节相同，有没有多出来或缺掉的配对。

用法: python scripts/compare_corpus.py <目录甲> <目录乙>
用来核对"从 XLS 源码重新建出来的语料"和整理包里的语料是不是同一份。退出码 0 = 完全相同。
"""
import sys
from pathlib import Path

x, y = Path(sys.argv[1]), Path(sys.argv[2])


def pairs(d: Path):
    return {p.name for p in d.iterdir() if p.is_dir() and (p / "raw.ir").exists() and (p / "opt.ir").exists()}


px, py = pairs(x), pairs(y)
same = diff = 0
for t in sorted(px & py):
    ok = all((x / t / f).read_bytes() == (y / t / f).read_bytes() for f in ("raw.ir", "opt.ir"))
    same += ok
    diff += not ok
    if not ok and diff <= 10:
        print("内容不同:", t)
for t in sorted(px - py)[:10]:
    print("只在甲:", t)
for t in sorted(py - px)[:10]:
    print("只在乙:", t)
print(f"{x.name} 对 {y}: 甲 {len(px)} 对，乙 {len(py)} 对，逐字节相同 {same}，内容不同 {diff}，"
      f"只在甲 {len(px - py)}，只在乙 {len(py - px)}")
sys.exit(0 if diff == 0 and px == py else 1)
