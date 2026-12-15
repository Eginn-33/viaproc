#!/usr/bin/env python3
"""把跑表留下的全部反例在官方解释器 eval_proc_main 上重放一遍，和记录里的结论对照。

在工作目录里跑（目录下有语料目录和 results/，XLS_DIR 指向官方发布包）。
用法: python scripts/replay_all.py <语料名> [--shard i/n] [--out 输出目录，默认 results/<语料名>]
读 results/<语料名>/mutants*.jsonl 里结论为 DIFFERENT 的每一条，取原始 IR、改坏的 IR 和同目录下的 cex.json，
先在自己的具体模拟上重现（重现不了算不一致），再交官方解释器，写一行到 <输出目录>/replay.shard<i>.jsonl（不分片时是 replay.jsonl）。可以中断后接着跑。
退出码 0 = 每一条重放出来的"官方解释器上输出是否不同"都和记录里的一样。
"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.setrecursionlimit(100000)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from viaproc import bmc as bmc_mod, ir  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("corpus")
ap.add_argument("--shard", default="")
ap.add_argument("--out", default="")
a = ap.parse_args()
si, sn = (int(x) for x in a.shard.split("/")) if a.shard else (0, 1)
res = Path("results") / a.corpus
out = Path(a.out) if a.out else res
out.mkdir(parents=True, exist_ok=True)

recs = []
for p in sorted(res.glob("mutants*.jsonl")):
    for line in p.read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            if r.get("verdict") == "DIFFERENT":
                recs.append(r)
recs.sort(key=lambda r: (r["tag"], r["mutant"]))
done = set()
for p in sorted(out.glob("replay*.jsonl")):
    for line in p.read_text().splitlines():
        if line.strip():
            j = json.loads(line)
            done.add((j["tag"], j["mutant"]))
mine = out / (f"replay.shard{si}.jsonl" if a.shard else "replay.jsonl")
n = bad = confirmed = 0
with mine.open("a") as log:
    for k, r in enumerate(recs):
        if k % sn != si or (r["tag"], r["mutant"]) in done:
            continue
        rec = {"tag": r["tag"], "mutant": r["mutant"], "recorded": r.get("confirmed_official")}
        t = time.time()
        try:
            cex = json.loads((Path(r["b"]).parent / "cex.json").read_text())
            pa, pb = ir.parse_package(Path(r["a"]).read_text()), ir.parse_package(Path(r["b"]).read_text())
            if cex["a"]["sha256"] != pa.sha256 or cex["b"]["sha256"] != pb.sha256:
                raise RuntimeError("反例文件和 IR 对不上")
            if cex["source"] == "free-sim":
                # 只在"数据中途才到"的环境下才有的差异：官方解释器的预装队列重放不了，只在自己的具体模拟上重现
                fr = bmc_mod.free_replay(pa, pb, cex)
                rec.update(free_first_diff=fr, official_differ=None,
                           same_as_recorded=(fr is not None and r.get("confirmed_official") is None))
            else:
                rp = bmc_mod.replay(pa, pb, r["a"], r["b"], cex, official=True)
                if rp["internal_first_diff"] is None:
                    raise RuntimeError("反例在自己的具体模拟上重现不了")
                differ = bool(rp.get("official_outputs_differ"))
                if not differ:   # 和 prove 里一样：这次激活的差异在输出上还看不出来时，补数据多跑几次
                    for extra, seed in ((8, 1), (24, 2), (64, 3)):
                        rp2 = bmc_mod.replay(pa, pb, r["a"], r["b"], cex, official=True, extra_ticks=extra, pad_seed=seed)
                        if rp2.get("official_outputs_differ"):
                            differ = True
                            break
                rec.update(official_differ=differ, official_a=rp.get("official_a"), official_b=rp.get("official_b"),
                           same_as_recorded=(differ == bool(r.get("confirmed_official"))))
        except Exception as e:  # noqa
            rec.update(same_as_recorded=False, reason=f"{type(e).__name__}: {str(e)[:200]}")
        rec["secs"] = round(time.time() - t, 2)
        log.write(json.dumps(rec, ensure_ascii=False) + "\n")
        log.flush()
        n += 1
        confirmed += bool(rec.get("official_differ"))
        bad += not rec["same_as_recorded"]
print(f"{a.corpus} {a.shard or '全部'}: 重放 {n} 条，官方解释器上输出不同 {confirmed} 条，和记录不一致 {bad} 条")
sys.exit(0 if bad == 0 else 1)
