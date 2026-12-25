#!/usr/bin/env python3
"""第三轮（状态之间的算术关系）补跑：只跑以前判成 UNKNOWN 的配对和负例。

  python scripts/third_round.py <结果目录> <输出 jsonl> [--budget 300] [--shard i/n] [--only 字样,...]

从 <结果目录>/pairs*.jsonl、mutants*.jsonl 里挑出 verdict 为 UNKNOWN 的记录，对每一条用同样的
mode、obs_recv 跑 prove.prove_third（第二轮的设置再加算术关系候选），证出来的证书交 check.py
用两个求解器复查。前两轮和找差异的各个阶段都是定了种子的：原记录不是靠时间上限判成 UNKNOWN 的那些题，
完整流程的新结论就是这里的结论；原记录是时间用完的那些题，前两轮这里不重跑，沿用原记录的 UNKNOWN。已经跑过的（输出文件里已有的）跳过，可以断点续跑。
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.setrecursionlimit(100000)
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from viaproc import check as check_mod  # noqa: E402
from viaproc import ir  # noqa: E402
from viaproc.prove import ProveOptions, prove_third  # noqa: E402


def records(res_dir: Path, kinds=("pairs", "mutants")):
    for kind in kinds:
        for f in sorted(res_dir.glob(f"{kind}*.jsonl")):
            for line in f.read_text().splitlines():
                r = json.loads(line)
                if r.get("verdict") == "UNKNOWN":
                    yield kind, r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("res_dir")
    ap.add_argument("out")
    ap.add_argument("--budget", type=float, default=300.0)
    ap.add_argument("--check-timeout", type=float, default=300.0)
    ap.add_argument("--shard", default="")
    ap.add_argument("--only", default="")
    ap.add_argument("--limit", type=int, default=0, help="这一次最多新跑几条，0 = 不限")
    ap.add_argument("--kinds", default="pairs,mutants", help="先跑哪一类：pairs、mutants，逗号分隔")
    a = ap.parse_args()
    si, sn = (int(x) for x in a.shard.split("/")) if a.shard else (0, 1)
    out = Path(a.out)
    done = set()
    if out.exists():
        for line in out.read_text().splitlines():
            r = json.loads(line)
            done.add((r["kind"], r["a"], r["b"], r["mode"]))
    k = new = 0
    with out.open("a") as log:
        for kind, r in records(Path(a.res_dir), tuple(a.kinds.split(","))):
            key = (kind, r["a"], r["b"], r["mode"])
            if a.only and not any(o in r["a"] for o in a.only.split(",")):
                continue
            k += 1
            if (k - 1) % sn != si or key in done:
                continue
            if a.limit and new >= a.limit:
                break
            new += 1
            t0 = time.time()
            ta, tb = Path(r["a"]).read_text(), Path(r["b"]).read_text()
            rec = {"kind": kind, "a": r["a"], "b": r["b"], "mode": r["mode"], "obs_recv": r.get("obs_recv", True),
                   "tag": r.get("tag"), "mutant": r.get("mutant"), "old_reason": r.get("reason")}
            try:
                po = ProveOptions(mode=r["mode"], obs_recv=r.get("obs_recv", True), budget=a.budget,
                                  second_round=False)
                pr = prove_third(ir.parse_package(ta), ir.parse_package(tb), po)
                rec["prove_s"] = round(time.time() - t0, 2)
                rec["third"] = pr.verdict
                rec["reason"] = pr.reason
                rec["stats"] = {x: pr.stats.get(x) for x in ("rounds", "ctis", "side", "lemmas", "total_s", "uf")}
                if pr.verdict == "EQUIVALENT":
                    cert = pr.cert
                    rec["cert_format"] = cert["format"]
                    rec["lin"] = sum(1 for q in cert["side"] if q[0] == "lin")
                    t1 = time.time()
                    ck = check_mod.check_certificate(ta, tb, cert, timeout_s=a.check_timeout)
                    rec["check_s"] = round(time.time() - t1, 2)
                    rec["check_level"] = ck["level"]
                    rec["refuted"] = ck["refuted"]
                    rec["conflict_free"] = ck["conflict_free"]
                    cdir = out.parent / "third_certs" / (r.get("tag") or Path(r["a"]).parent.name) / (
                        f"m{r['mutant']:02d}" if kind == "mutants" else r["mode"])
                    cdir.mkdir(parents=True, exist_ok=True)
                    (cdir / "cert.json").write_text(json.dumps(cert, indent=1))
                    rec["cert_path"] = str(cdir / "cert.json")
            except Exception as e:  # noqa
                rec["third"] = "ERROR"
                rec["reason"] = f"{type(e).__name__}: {e}"
            rec["total_s"] = round(time.time() - t0, 2)
            log.write(json.dumps(rec, ensure_ascii=False) + "\n")
            log.flush()
            print(f"{rec['third']:10s} {kind:7s} {(rec['tag'] or '')[:60]:60s} {rec['total_s']:7.1f}s "
                  f"{rec.get('check_level', '')} lin={rec.get('lin', '')}", flush=True)


if __name__ == "__main__":
    main()
