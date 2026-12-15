#!/usr/bin/env python3
"""对拍：本工具的语义 vs XLS 官方 IR 解释器。在工作目录里跑，结果写到当前目录的 difftest_<语料目录名>.json。

对语料里每个单 proc 的 raw.ir 和 opt.ir，各取若干组随机输入队列，
比较两边每个发送通道的输出序列是否完全一致。
"""
import json
import os
import random
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.setrecursionlimit(100000)

from viaproc import ir, sim, xls  # noqa: E402

CORPUS = Path(os.environ.get("CORPUS", "corpus"))   # 换语料目录：CORPUS=corpus_split
RUNS = int(sys.argv[1]) if len(sys.argv) > 1 else 6
TICKS = int(sys.argv[2]) if len(sys.argv) > 2 else 12
ONLY = sys.argv[3] if len(sys.argv) > 3 else None


def main():
    index = json.loads((CORPUS / "index.json").read_text())
    rng = random.Random(20261213)
    results = []
    for m in index:
        if m.get("opt_rc") != 0 or m.get("raw", {}).get("procs", 1) != 1:
            continue
        if ONLY and ONLY not in m["tag"]:
            continue
        for which in ("raw", "opt"):
            path = CORPUS / m["tag"] / f"{which}.ir"
            rec = {"tag": m["tag"], "which": which}
            t0 = time.time()
            try:
                pkg = ir.parse_package(path.read_text())
            except ir.Unsupported as e:
                rec.update(status="unsupported", detail=str(e))
                results.append(rec)
                print(f"unsupported    {m['tag'][:52]:52s} {which} {e}", flush=True)
                continue
            except Exception as e:  # noqa
                rec.update(status="parse_error", detail=f"{type(e).__name__}: {e}"[:200])
                results.append(rec)
                print(f"parse_error    {m['tag'][:52]:52s} {which} {type(e).__name__}: {str(e)[:150]}", flush=True)
                continue
            status, detail, compared = "match", "", 0
            try:
                for r in range(RUNS):
                    queues = sim.random_queues(pkg, TICKS, rng)
                    mine, stalled = sim.run_fifo(pkg, queues, TICKS)
                    theirs, err = xls.eval_proc(str(path), pkg, queues, TICKS)
                    if theirs is None:
                        if stalled == "stall" and "deadlock" in err.lower():
                            compared += 1
                            continue
                        if stalled == "assert" and "assert" in err.lower():
                            compared += 1
                            continue
                        status, detail = "official_error", err
                        break
                    if stalled:
                        status, detail = "mismatch", "我这边停了，官方没停"
                        break
                    for ch, vals in mine.items():
                        if theirs.get(ch, []) != vals:
                            status = "mismatch"
                            detail = f"run {r} 通道 {ch}: 我 {str(vals)[:120]} 官方 {str(theirs.get(ch))[:120]}"
                            break
                    if status != "match":
                        break
                    compared += 1
            except ir.Unsupported as e:
                status, detail = "unsupported", str(e)
            except Exception as e:  # noqa
                status, detail = "my_error", f"{type(e).__name__}: {e} | " + traceback.format_exc().strip().splitlines()[-3][:160]
            rec.update(status=status, detail=detail, compared=compared, secs=round(time.time() - t0, 2))
            results.append(rec)
            print(f"{status:14s} {m['tag'][:52]:52s} {which} {compared}/{RUNS} {detail[:150]}", flush=True)
    from collections import Counter
    c = Counter(r["status"] for r in results)
    print("\n汇总:", dict(c))
    Path(f"difftest_{CORPUS.name}.json").write_text(json.dumps(results, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
