#!/usr/bin/env python3
"""负例里"判了不同、但官方解释器重放没能确认"的记录，换成 assume 方式再判一次。

背景：默认的 ignore 方式不管断言（和官方有限步检查一致），找到的反例输入可能先让断言失败；
官方解释器遇到断言失败就中止，于是两边都停在同一处、看不到后面的输出差异。
这些记录在 ignore 口径下确实"不同"，但不能算"官方解释器已确认"。这里补一个问题：
只看断言都成立的输入（assume 方式），两边还有没有差异？

在工作目录里跑:
  python scripts/assume_recheck.py <语料目录> <结果目录> [--budget 300]
读 <结果目录>/mutants*.jsonl，输出 <结果目录>/assume_recheck.jsonl 和 <结果目录>/assume_recheck/<配对>/mNN/，
可以中断后接着跑。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.setrecursionlimit(100000)

from viaproc.cli import _save, _slim, _wait_for_memory   # noqa: E402
from viaproc.run import Options, analyze                 # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus")
    ap.add_argument("out")
    ap.add_argument("--budget", type=float, default=300.0)
    a = ap.parse_args()
    corpus, out = Path(a.corpus), Path(a.out)
    log_path = out / "assume_recheck.jsonl"
    done = set()
    if log_path.exists():
        for line in log_path.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                done.add((r["tag"], r["mutant"]))
    todo = []
    for p in sorted(out.glob("mutants*.jsonl")):
        for line in p.read_text().splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if r["verdict"] == "DIFFERENT" and r.get("confirmed_official") is not True:
                todo.append(r)
    todo.sort(key=lambda r: (r["tag"], r["mutant"]))
    with log_path.open("a") as log:
        for r in todo:
            if (r["tag"], r["mutant"]) in done:
                continue
            raw = corpus / r["tag"] / "raw.ir"
            mpath = out / "mutants" / r["tag"] / f"m{r['mutant']:02d}" / "mutant.ir"
            rp = r.get("replay") or {}
            rec = {"tag": r["tag"], "mutant": r["mutant"], "kind": r["kind"], "desc": r["desc"],
                   "ignore_verdict": r["verdict"], "ignore_cex": r.get("cex_brief"),
                   "ignore_replay_aborted_on_assert": all("Assertion failure" in str(rp.get(k, "")) for k in ("official_a", "official_b"))}
            _wait_for_memory()
            res = analyze(str(raw), str(mpath), Options(mode="assume", prove_budget=a.budget))
            _save(out / "assume_recheck" / r["tag"] / f"m{r['mutant']:02d}", res)
            rec.update(_slim(res))
            log.write(json.dumps(rec, ensure_ascii=False) + "\n")
            log.flush()
            print(f"{rec['verdict']:11s} {r['tag'][:60]:60s} m{r['mutant']:02d} 复查 {rec.get('check_level')} "
                  f"官方重放确认 {rec.get('confirmed_official')}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
