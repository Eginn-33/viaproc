#!/usr/bin/env python3
"""核对 net_mutants.flat_text 的改名这一步：展平前后的网络，官方解释器跑出来的输出要逐个相同。

  python scripts/net_flat_check.py <语料目录> <网络结果目录> [输出 json]

对判等价的每个多 proc 包的 raw.ir、opt.ir，各用 3 次和 20 次激活的随机输入跑展平前、展平后两份。
展平前那份只有在每个 proc 恰好一个实例时官方解释器才跑得完，跑不完的没有可比的，单独计数，并写明为什么
（有 proc 被实例化了几次 / 有没用到的 proc）。所以这里核到的只是「改 proc 名和节点编号不改变输出」；
flat_text 另外做的两件事——被实例化几次的 proc 复制成几份、去掉没用到的 proc——没有原样的输出可比，
官方解释器核不了。
"""
import json
import random
import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.setrecursionlimit(100000)
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]

from net_mutants import flat_text, top_pkg  # noqa: E402
from viaproc import net, xls  # noqa: E402
from viaproc.values import random_value  # noqa: E402


def why_not(text: str) -> str:
    """官方解释器跑不了原样这份的原因：multi 有 proc 被实例化了几次，unused 有没用到的 proc，none 都没有。"""
    p = net.parse(text)
    n = Counter(x.proc for x in net.elaborate(p)[0])
    multi, unused = max(n.values()) > 1, set(p.procs) - set(n)
    return "+".join([w for w, c in (("multi", multi), ("unused", unused)) if c]) or "none"


def main():
    corpus, res = Path(sys.argv[1]), Path(sys.argv[2])
    tags = sorted({r["tag"] for f in res.glob("pairs*.jsonl") for r in map(json.loads, f.read_text().splitlines())
                   if r.get("verdict") == "EQUIVALENT" and r.get("network")})
    count = {"files": 0, "compared": 0, "same": 0, "different": 0, "original_not_runnable": 0, "flat_not_runnable": 0,
             "not_runnable_why": Counter()}
    for tag in tags:
        for w in ("raw", "opt"):
            path = corpus / tag / f"{w}.ir"
            text = path.read_text()
            pkg, rng = top_pkg(text), random.Random(5)
            ins = [c for c in pkg.proc.channels.values() if c.direction == "in"]
            ran = flat_ran = 0
            same = True
            with tempfile.NamedTemporaryFile("w", suffix=".ir") as fh:
                fh.write(flat_text(text))
                fh.flush()
                for ticks in (3, 20):
                    q = {c.name: [random_value(c.type, rng) for _ in range(ticks)] for c in ins}
                    o0, _ = xls.eval_proc(str(path), pkg, q, ticks)
                    o1, _ = xls.eval_proc(fh.name, pkg, q, ticks)
                    flat_ran += o1 is not None
                    if o0 is not None:
                        ran += 1
                        same &= o0 == o1
            count["files"] += 1
            count["flat_not_runnable"] += not flat_ran
            if ran:
                count["compared"] += 1
                count["same" if same else "different"] += 1
            else:
                count["original_not_runnable"] += 1
                count["not_runnable_why"][why_not(text)] += 1
            if not same:
                print(f"不一样: {tag} {w}.ir")
    print(json.dumps(count, ensure_ascii=False))
    if len(sys.argv) > 3:
        Path(sys.argv[3]).write_text(json.dumps(count, indent=1) + "\n")
    sys.exit(1 if count["different"] or count["flat_not_runnable"] else 0)


if __name__ == "__main__":
    main()
