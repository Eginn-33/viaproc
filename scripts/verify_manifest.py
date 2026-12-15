#!/usr/bin/env python3
"""核对整理包：MANIFEST.tsv 里每个文件都在、字节数和 SHA-256 都对得上，包里也没有清单之外的文件。

用法: python scripts/verify_manifest.py <解包后的顶层目录>
"""
import hashlib
import sys
from pathlib import Path

top = Path(sys.argv[1])
rows = (top / "MANIFEST.tsv").read_text(encoding="utf-8").splitlines()[1:]
missing = size_bad = hash_bad = 0
listed = set()
for row in rows:
    rel, size, digest = row.split("\t")
    listed.add(rel)
    p = top / rel
    if not p.is_file():
        missing += 1
        print("缺文件:", rel)
        continue
    data = p.read_bytes()
    if len(data) != int(size):
        size_bad += 1
        print("大小不对:", rel)
    elif hashlib.sha256(data).hexdigest() != digest:
        hash_bad += 1
        print("内容不对:", rel)
extra = [p.relative_to(top).as_posix() for p in sorted(top.rglob("*"))
         if p.is_file() and not p.is_symlink() and p.relative_to(top).as_posix() not in listed
         and p.relative_to(top).as_posix() != "MANIFEST.tsv" and p.relative_to(top).parts[0] != "work"]
for e in extra[:20]:
    print("清单外的文件:", e)
print(f"清单 {len(rows)} 个文件：缺 {missing}，大小不对 {size_bad}，内容不对 {hash_bad}，清单外 {len(extra)}")
sys.exit(0 if missing == size_bad == hash_bad == 0 and not extra else 1)
