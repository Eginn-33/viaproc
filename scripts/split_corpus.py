#!/usr/bin/env python3
"""把语料里"一个包多个 proc"的 IR 拆成一个个单 proc 的配对，扩大能查的范围。

做法：对每份未优化的 IR（raw.ir），把每个"叶子 proc"（自己不声明通道、不实例化子 proc 的）
连同包里全部函数单独存成一份 IR，标成 top，然后对这份 IR 重新跑官方 opt_main 得到 opt.ir。
所以每一对仍然是"官方优化器的真实输入和真实输出"。

在工作目录里跑（XLS_DIR 默认 xls）：
  python scripts/split_corpus.py [源语料目录，默认 corpus] [输出目录，默认 corpus_split]
输出目录名：<上游路径>--<IR 里的 proc 名>。
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

XLS = Path(os.environ.get("XLS_DIR", "xls")).resolve()
SRC = Path(sys.argv[1] if len(sys.argv) > 1 else "corpus").resolve()
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else "corpus_split").resolve()

HEAD_RE = re.compile(r"^(top\s+)?(fn|proc)\s+(\w+)")


def blocks(text: str):
    """返回 (包头几行, [(种类, 名字, 是否 top, 文本)])。"""
    header, items, cur = [], [], None
    for line in text.splitlines():
        if cur is None:
            m = HEAD_RE.match(line)
            if m:
                cur = [m.group(2), m.group(3), bool(m.group(1)), [line]]
            elif line.strip():
                header.append(line)
            continue
        cur[3].append(line)
        if line == "}":
            items.append((cur[0], cur[1], cur[2], "\n".join(cur[3])))
            cur = None
    return header, items


def run(cmd, timeout=180, cwd=None):
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd)
        return p.returncode, p.stdout, p.stderr, time.time() - t0
    except subprocess.TimeoutExpired:
        return -9, "", "TIMEOUT", time.time() - t0


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    index, seen, used = [], {}, set()
    stats = {"packages": 0, "procs": 0, "non_leaf": 0, "duplicate": 0, "opt_fail": 0, "pairs": 0}
    for d in sorted(SRC.iterdir()):
        raw = d / "raw.ir"
        if not (d.is_dir() and raw.exists() and (d / "opt.ir").exists()):
            continue
        text = raw.read_text()
        header, items = blocks(text)
        procs = [it for it in items if it[0] == "proc"]
        if len(procs) < 2:
            continue                       # 单 proc 的包已经在原语料里了
        stats["packages"] += 1
        fns = [it[3] for it in items if it[0] == "fn"]
        for _, name, _top, body in procs:
            stats["procs"] += 1
            inner = body.splitlines()[1:]
            if any(l.strip().startswith(("chan ", "proc_instantiation ")) for l in inner):
                stats["non_leaf"] += 1
                continue
            body_top = re.sub(r"^(top\s+)?proc\s", "top proc ", body, count=1)
            key = hashlib.sha256((re.sub(r"^top proc \w+", "", body_top) + "\n".join(fns)).encode()).hexdigest()
            if key in seen:
                stats["duplicate"] += 1
                continue
            tag = f"{d.name.split('--')[0]}--{name}"
            if len(tag) > 180:
                tag = tag[:160] + "-" + key[:12]
            if tag in used:                # 同一个文件里同名但内容不同的 proc
                tag = f"{tag}-{key[:8]}"
            used.add(tag)
            seen[key] = tag
            od = OUT / tag
            od.mkdir(exist_ok=True)
            alone = "\n".join(header) + "\n\n" + "\n\n".join(fns + [body_top]) + "\n"
            (od / "raw.ir").write_text(alone)
            meta = {"tag": tag, "from": d.name, "proc": name}
            rc, so, se, dt = run([str(XLS / "opt_main"), "raw.ir"], cwd=od)
            meta["opt_rc"], meta["opt_s"] = rc, round(dt, 2)
            if rc != 0:
                meta["opt_err"] = (se.strip().splitlines() or [""])[-1][:300]
                stats["opt_fail"] += 1
                (od / "raw.ir").rename(od / "raw.ir.optfail")
            else:
                (od / "opt.ir").write_text(so)
                stats["pairs"] += 1
            (od / "meta.json").write_text(json.dumps(meta, indent=1))
            index.append(meta)
    (OUT / "index.json").write_text(json.dumps(index, indent=1))
    (OUT / "stats.json").write_text(json.dumps(stats, indent=1))
    print(json.dumps(stats, ensure_ascii=False))
    for m in index:
        if m["opt_rc"] != 0:
            print("  优化失败:", m["tag"], m.get("opt_err", "")[:160])


if __name__ == "__main__":
    sys.exit(main())
