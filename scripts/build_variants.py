#!/usr/bin/env python3
"""扩大查找面：对每份 raw.ir，用官方 opt_main 的不同开关各优化一遍，得到更多"优化前后"配对。

在工作目录里跑（XLS_DIR 默认 xls；输出目录用环境变量 VARIANTS_OUT 指定，默认 corpus_var）：
  python scripts/build_variants.py <语料目录> [<语料目录> ...]
  只重做某几种变体：ONLY_VARIANTS=rs,o1 python scripts/build_variants.py ...（其余变体的已有结果保留）
输出: <输出目录>/<原目录名>@<变体名>/{raw.ir, opt.ir, meta.json}，以及 index.json、stats.json。

只收：官方 opt_main 正常结束、且结果和默认开关的 opt.ir 及前面的变体都不一样的。
每一对都是官方优化器的真实输入和输出，没有手改。
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

XLS = Path(os.environ.get("XLS_DIR", "xls")).resolve()
OUT = Path(os.environ.get("VARIANTS_OUT", "corpus_var")).resolve()

VARIANTS = [
    ("o1", ["--opt_level=1"]),
    ("o2", ["--opt_level=2"]),
    ("ctx", ["--use_context_narrowing_analysis"]),
    ("thr", ["--optimize_for_best_case_throughput"]),
    ("rs", ["--enable_resource_sharing", "--force_resource_sharing", "--delay_model=unit"]),
    ("sel8", ["--convert_array_index_to_select=8"]),
    ("split0", ["--split_next_value_selects=0"]),
    ("split64", ["--split_next_value_selects=64"]),
]


def run(cmd, timeout=180, cwd=None):
    t = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd)
        return p.returncode, p.stdout, p.stderr, time.time() - t
    except subprocess.TimeoutExpired:
        return -9, "", "timeout", time.time() - t


def sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def single_proc(text: str) -> bool:
    n = 0
    for line in text.splitlines():
        s = line.lstrip()
        if s.startswith("proc ") or s.startswith("top proc "):
            n += 1
    return n == 1


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    only = [x for x in os.environ.get("ONLY_VARIANTS", "").split(",") if x]
    todo = [(v, f) for v, f in VARIANTS if not only or v in only]
    index, stats = [], {"pairs_in": 0, "made": 0, "same": 0, "opt_fail": 0}
    per_variant = {v: {"made": 0, "same": 0, "fail": 0} for v, _ in VARIANTS}
    if only and (OUT / "index.json").exists():      # 保留其余变体的已有记录
        index = [m for m in json.loads((OUT / "index.json").read_text()) if m["variant"] not in only]
        old = json.loads((OUT / "stats.json").read_text())
        for v, _ in VARIANTS:
            if v not in only and v in old.get("per_variant", {}):
                per_variant[v] = old["per_variant"][v]
    for corpus in sys.argv[1:]:
        for d in sorted(Path(corpus).resolve().iterdir()):
            raw, opt = d / "raw.ir", d / "opt.ir"
            if not (raw.exists() and opt.exists()):
                continue
            raw_text = raw.read_text()
            if not single_proc(raw_text):
                continue
            stats["pairs_in"] += 1
            seen = {sha(opt.read_text())}
            if only:                                 # 和已有的其他变体也要去重
                for other in OUT.glob(d.name + "@*"):
                    if other.name.rsplit("@", 1)[1] not in only and (other / "opt.ir").exists():
                        seen.add(sha((other / "opt.ir").read_text()))
            for vname, flags in todo:
                rc, so, se, dt = run([str(XLS / "opt_main"), "raw.ir"] + flags, cwd=d)
                if rc != 0 or not so.strip():
                    per_variant[vname]["fail"] += 1
                    index.append({"tag": f"{d.name}@{vname}", "from": d.name, "variant": vname, "flags": flags,
                                  "opt_rc": rc, "err": se.strip().splitlines()[-1][:200] if se.strip() else ""})
                    continue
                h = sha(so)
                if h in seen:       # 和默认开关的结果或别的变体一模一样，不重复收
                    per_variant[vname]["same"] += 1
                    continue
                seen.add(h)
                od = OUT / f"{d.name}@{vname}"
                od.mkdir(exist_ok=True)
                shutil.copyfile(raw, od / "raw.ir")
                (od / "opt.ir").write_text(so)
                meta = {"tag": od.name, "from": d.name, "variant": vname, "flags": flags, "opt_rc": 0,
                        "opt_s": round(dt, 2)}
                (od / "meta.json").write_text(json.dumps(meta, indent=1))
                index.append(meta)
                per_variant[vname]["made"] += 1
    stats["per_variant"] = per_variant
    stats["made"] = sum(x["made"] for x in per_variant.values())
    stats["same"] = sum(x["same"] for x in per_variant.values())
    stats["opt_fail"] = sum(x["fail"] for x in per_variant.values())
    (OUT / "index.json").write_text(json.dumps(index, indent=1))
    (OUT / "stats.json").write_text(json.dumps(stats, indent=1))
    print(json.dumps(stats, indent=1))


if __name__ == "__main__":
    main()
