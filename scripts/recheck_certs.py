#!/usr/bin/env python3
"""把跑表留下的全部等价证书用独立复查器重查一遍（只用 check.py，不调用找证书的代码）。

在工作目录里跑（目录下有语料目录和 results/）。
用法: python scripts/recheck_certs.py <语料名> [--shard i/n] [--out 输出目录，默认 results/<语料名>]
读 results/<语料名>/pairs*.jsonl 里结论为 EQUIVALENT 的每一条，取它的 raw.ir、opt.ir 和
results/<语料名>/pairs/<配对>/<方式>/cert.json，写一行结果到 <输出目录>/recheck.shard<i>.jsonl
（不分片时是 recheck.jsonl）。可以中断后接着跑。退出码 0 = 查到的每一份都被两个求解器确认。
"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.setrecursionlimit(100000)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from viaproc import check as check_mod  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("corpus")
ap.add_argument("--shard", default="")
ap.add_argument("--out", default="")
ap.add_argument("--timeout", type=float, default=300.0)
a = ap.parse_args()
si, sn = (int(x) for x in a.shard.split("/")) if a.shard else (0, 1)
res = Path("results") / a.corpus
out = Path(a.out) if a.out else res
out.mkdir(parents=True, exist_ok=True)

recs = []
for p in sorted(res.glob("pairs*.jsonl")):
    for line in p.read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            if r["verdict"] == "EQUIVALENT":
                recs.append(r)
recs.sort(key=lambda r: (r["tag"], r.get("mode", "")))
done = set()
for p in sorted(out.glob("recheck*.jsonl")):
    for line in p.read_text().splitlines():
        if line.strip():
            j = json.loads(line)
            done.add((j["tag"], j["mode"]))
mine = out / (f"recheck.shard{si}.jsonl" if a.shard else "recheck.jsonl")
n = bad = 0
with mine.open("a") as log:
    for k, r in enumerate(recs):
        if k % sn != si or (r["tag"], r["mode"]) in done:
            continue
        cert_path = res / "pairs" / r["tag"] / r["mode"] / "cert.json"
        rec = {"tag": r["tag"], "mode": r["mode"]}
        t = time.time()
        try:
            ta, tb = Path(r["a"]).read_text(), Path(r["b"]).read_text()
            ck = check_mod.check_certificate(ta, tb, json.loads(cert_path.read_text()), timeout_s=a.timeout)
            rec.update(level=ck["level"], ok=ck["ok"], refuted=ck["refuted"], conflict_free=ck["conflict_free"],
                       lemmas={x: ck["lemmas"][x] for x in ("count", "all", "some", "none", "sat")})
        except Exception as e:  # noqa
            rec.update(level="error", ok=False, reason=f"{type(e).__name__}: {str(e)[:200]}")
        rec["secs"] = round(time.time() - t, 2)
        log.write(json.dumps(rec, ensure_ascii=False) + "\n")
        log.flush()
        n += 1
        bad += not rec["ok"]
print(f"{a.corpus} {a.shard or '全部'}: 查了 {n} 份，没被两个求解器都确认的 {bad} 份")
sys.exit(0 if bad == 0 else 1)
