#!/usr/bin/env python3
"""抽样从头重证：在已判等价的配对里均匀挑若干对，重新找证书，和跑表留下的证书逐字比较。

在工作目录里跑（目录下有语料目录和 results/）。
用法: python scripts/reprove_sample.py <语料名> <最多几对> [--max-prove-secs 3] [--mode ignore]
只挑记录里证明用时不超过 --max-prove-secs 的配对（证书由固定种子的搜索给出，不受机器快慢影响；
用时长的配对会碰到求解超时，超时落在哪一步跟机器负载有关，证书可以不同而都正确）。
退出码 0 = 挑到的每一对都重新判出 EQUIVALENT 且证书逐字相同。
"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.setrecursionlimit(100000)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from viaproc import ir  # noqa: E402
from viaproc.prove import ProveOptions, prove  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("corpus")
ap.add_argument("limit", type=int)
ap.add_argument("--max-prove-secs", type=float, default=3.0)
ap.add_argument("--mode", default="ignore")
a = ap.parse_args()
res = Path("results") / a.corpus
recs = []
for p in sorted(res.glob("pairs*.jsonl")):
    for line in p.read_text().splitlines():
        if line.strip():
            recs.append(json.loads(line))
todo = sorted((r for r in recs if r["verdict"] == "EQUIVALENT" and r.get("mode") == a.mode
               and r["times"].get("prove", 1e9) <= a.max_prove_secs), key=lambda r: r["tag"])
picked = todo[::max(1, len(todo) // a.limit)][:a.limit]
same = diff = 0
for r in picked:
    old = json.loads((res / "pairs" / r["tag"] / a.mode / "cert.json").read_text())
    pa, pb = ir.parse_package(Path(r["a"]).read_text()), ir.parse_package(Path(r["b"]).read_text())
    t = time.time()
    pr = prove(pa, pb, ProveOptions(mode=a.mode, budget=300.0, second_round=False))
    ok = pr.verdict == "EQUIVALENT" and json.dumps(pr.cert, sort_keys=True) == json.dumps(old, sort_keys=True)
    same += ok
    diff += not ok
    if not ok:
        print("不同:", r["tag"], pr.verdict, pr.reason, round(time.time() - t, 1))
print(f"{a.corpus}: 候选 {len(todo)} 对，挑了 {len(picked)} 对重证，证书逐字相同 {same}，不同 {diff}")
sys.exit(0 if diff == 0 and picked else 1)
