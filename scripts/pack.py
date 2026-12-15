#!/usr/bin/env python3
"""把仓库和工作目录里的语料、日志、结果收成一个 zip，附每个文件的大小和 SHA-256。

用法: python scripts/pack.py <工作目录> <输出 zip> [包内顶层目录名，默认 viaproc-set]
包内结构:
  <顶层>/repo/...        仓库（代码、脚本、文档；不含 .git 和缓存）
  <顶层>/corpus/...      工作目录下的 corpus、corpus_split、corpus_var
  <顶层>/evidence/...    工作目录下的 logs、deep_demo、results*、difftest_*.json
  <顶层>/MANIFEST.tsv    路径、字节数、sha256
"""
import hashlib
import os
import sys
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WORK = Path(sys.argv[1]).resolve()
ZIP = Path(sys.argv[2]).resolve()
TOP = sys.argv[3] if len(sys.argv) > 3 else "viaproc-set"

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "build", "dist"}


def walk(root: Path):
    for p in sorted(root.rglob("*")):
        if p.is_symlink() or not p.is_file():
            continue
        if any(part in SKIP_DIRS for part in p.relative_to(root).parts) or p.suffix == ".pyc":
            continue
        yield p


items = [(p, f"repo/{p.relative_to(REPO).as_posix()}") for p in walk(REPO)]
for d in ("corpus", "corpus_split", "corpus_var"):
    if (WORK / d).is_dir() and os.environ.get("PACK_NO_CORPUS") != "1":   # PACK_NO_CORPUS=1：不带语料的小包
        items += [(p, f"corpus/{d}/{p.relative_to(WORK / d).as_posix()}") for p in walk(WORK / d)]
for d in sorted(x.name for x in WORK.iterdir() if x.is_dir() and not x.is_symlink()):
    if d in ("logs", "deep_demo") or d.startswith("results"):
        items += [(p, f"evidence/{d}/{p.relative_to(WORK / d).as_posix()}") for p in walk(WORK / d)]
items += [(p, f"evidence/{p.name}") for p in sorted(WORK.glob("difftest_*.json"))]

rows, total, groups = [], 0, {}
ZIP.parent.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(ZIP, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
    for p, arc in items:
        data = p.read_bytes()
        z.writestr(f"{TOP}/{arc}", data)
        rows.append(f"{arc}\t{len(data)}\t{hashlib.sha256(data).hexdigest()}")
        total += len(data)
        key = "/".join(arc.split("/")[:2]) if arc.split("/")[0] in ("corpus", "evidence") else arc.split("/")[0]
        g = groups.setdefault(key, [0, 0])
        g[0] += 1
        g[1] += len(data)
    z.writestr(f"{TOP}/MANIFEST.tsv", "path\tbytes\tsha256\n" + "\n".join(rows) + "\n")

with zipfile.ZipFile(ZIP) as z:
    bad = z.testzip()
    n = len(z.namelist())
print(f"文件 {len(items)} 个，原始 {total / 1e6:.1f} MB")
for k in sorted(groups):
    print(f"  {k:28s} {groups[k][0]:5d} 个  {groups[k][1] / 1e6:8.2f} MB")
print(f"zip {ZIP.name}: {ZIP.stat().st_size / 1e6:.1f} MB，条目 {n}，自检 {'通过' if bad is None else '损坏 ' + bad}")
print("sha256", hashlib.sha256(ZIP.read_bytes()).hexdigest())
