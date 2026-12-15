"""逐优化步验证的批量评测：对语料里每一对的 raw.ir 跑 steps，再独立复查整条链，记一行汇总。

在工作目录里跑:
  python scripts/steps_batch.py <语料目录> <输出目录> [--shard i/n] [--only a,b] [--exclude a,b]
                                [--step-budget 60] [--budget 1500] [--keep]
输出: <输出目录>/steps.jsonl（分片时是 steps.shard<i>.jsonl），可以中断后接着跑。
每对的链（中间 IR 和每一步的证书）验完、复查完就删，只留汇总；加 --keep 则留在 <输出目录>/steps/<配对名>/。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
import traceback
from pathlib import Path

sys.setrecursionlimit(100000)

from viaproc import ir, steps as steps_mod          # noqa: E402
from viaproc.cli import _pairs, _wait_for_memory    # noqa: E402
from viaproc.run import Options                     # noqa: E402


def one(d: Path, work: Path, a) -> dict:
    rec = {"tag": d.name}
    raw, optp = d / "raw.ir", d / "opt.ir"
    try:
        ir.parse_package(raw.read_text())
    except ir.Unsupported as e:
        rec.update(verdict="UNSUPPORTED", reason=str(e)[:200])
        return rec
    t0 = time.time()
    opt = Options(prove_budget=a.step_budget, bmc_budget=min(120.0, a.step_budget),
                  deep_sim_budget=min(15.0, a.step_budget))
    try:
        s = steps_mod.run_steps(str(raw), str(work), opt, total_budget=a.budget, expect_path=str(optp))
    except Exception as e:  # noqa
        rec.update(verdict="ERROR", reason=f"{type(e).__name__}: {str(e)[:200]}",
                   traceback=traceback.format_exc().strip().splitlines()[-3:])
        return rec
    rec.update(verdict=s["verdict"], check_level=s.get("check_level"), conflict_free=s.get("conflict_free"),
               dump_files=s["dump_files"], distinct=s["distinct"], counts=s["counts"],
               expect_matches=s.get("expect_matches"), steps_s=s["total_s"],
               steps=[{"index": x["index"], "passes": x["passes"], "verdict": x["verdict"],
                       "check_level": x.get("check_level"), "secs": x.get("secs"),
                       "reason": (x.get("reason") or "")[:120] or None} for x in s["steps"]],
               skipped=s["skipped"])
    if s["verdict"] == "EQUIVALENT":
        t1 = time.time()
        ck = steps_mod.check_chain(str(work), raw_path=str(raw), opt_path=str(optp) if s.get("expect_matches") else None)
        rec["chain_check"] = {"ok": ck["ok"], "level": ck.get("level"), "conflict_free": ck.get("conflict_free"),
                              "reason": ck.get("reason"), "secs": round(time.time() - t1, 2)}
    rec["total_s"] = round(time.time() - t0, 2)
    return rec


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus")
    ap.add_argument("out")
    ap.add_argument("--shard", default="")
    ap.add_argument("--only", default="")
    ap.add_argument("--exclude", default="")
    ap.add_argument("--step-budget", type=float, default=60.0, help="每一步证明阶段的时间上限（秒）")
    ap.add_argument("--budget", type=float, default=1500.0, help="每一对所有步合计的时间上限（秒）")
    ap.add_argument("--keep", action="store_true", help="保留每一对的链（中间 IR 和证书）")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    mine = out / (f"steps.shard{a.shard.split('/')[0]}.jsonl" if a.shard else "steps.jsonl")
    done = set()
    for lp in sorted(out.glob("steps*.jsonl")):
        for line in lp.read_text().splitlines():
            if line.strip():
                done.add(json.loads(line)["tag"])
    with mine.open("a") as log:
        for d in _pairs(Path(a.corpus), a.only, a.shard, a.exclude):
            if d.name in done:
                continue
            _wait_for_memory()
            work = out / "steps" / d.name
            shutil.rmtree(work, ignore_errors=True)
            rec = one(d, work, a)
            if not a.keep:
                shutil.rmtree(work, ignore_errors=True)
            log.write(json.dumps(rec, ensure_ascii=False) + "\n")
            log.flush()
            c = rec.get("counts") or {}
            print(f"{rec['verdict']:14s} {d.name[:56]:56s} 步 {c.get('steps', '-'):>3} "
                  f"链复查 {(rec.get('chain_check') or {}).get('ok', '-')} {rec.get('total_s', 0):7.1f}s "
                  f"{(rec.get('reason') or '')[:60]}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
